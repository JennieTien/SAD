"""登入。

- 正式登入：政大信箱（@g.nccu.edu.tw）驗證碼，見 email_auth.py。
- 學號＋密碼、測試帳號一鍵登入：僅限示範模式（DEMO_MODE=1），供課堂展示與自動化測試使用。
所有登入方式最後都呼叫 issue_token() 發放同樣的權杖，其餘 API 不需修改。
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from .. import clock, config, email_auth
from ..db import get_db, transaction
from ..deps import extract_token, get_current_user
from ..errors import ApiError
from ..security import hash_token, new_token, verify_password
from ..seed import DEMO_ACCOUNTS

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    student_no: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class EmailCodeIn(BaseModel):
    email: str = Field(min_length=1, max_length=120)


class EmailVerifyIn(BaseModel):
    email: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=1, max_length=12)
    name: str | None = Field(None, max_length=60)    # 第一次登入（建立帳號）時必填


class DemoLoginIn(BaseModel):
    student_no: str = Field(min_length=1, max_length=32)


def issue_token(conn, response: Response, user) -> dict:
    token = new_token()
    now = clock.now()
    with transaction(conn):
        conn.execute("DELETE FROM auth_token WHERE expires_at <= ?", (clock.iso(now),))
        conn.execute(
            "INSERT INTO auth_token(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (hash_token(token), user["user_id"], clock.iso(now),
             clock.iso(now + timedelta(hours=config.TOKEN_TTL_HOURS))),
        )
    response.set_cookie(
        config.COOKIE_NAME, token, httponly=True, samesite="lax", secure=config.COOKIE_SECURE,
        max_age=config.TOKEN_TTL_HOURS * 3600, path="/",
    )
    return {"token": token, "user": {"user_id": user["user_id"], "name": user["name"], "role": user["role"]}}


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/email/request-code")
def email_request_code(body: EmailCodeIn, request: Request, conn=Depends(get_db)):
    """寄送 6 位數登入驗證碼到政大信箱。"""
    return email_auth.request_code(conn, body.email, _client_ip(request))


@router.post("/email/verify")
def email_verify(body: EmailVerifyIn, response: Response, conn=Depends(get_db)):
    """驗證碼正確即登入；第一次登入的信箱會建立學生帳號（需要 name）。"""
    user = email_auth.verify_code(conn, body.email, body.code, body.name)
    return issue_token(conn, response, user)


@router.get("/methods")
def login_methods():
    return {"email_domain": config.EMAIL_DOMAIN, "password_login": config.DEMO_MODE,
            "demo_mode": config.DEMO_MODE, "mail_configured": bool(config.SMTP_HOST),
            "code_ttl_minutes": config.EMAIL_CODE_TTL_MINUTES}


@router.post("/login")
def login(body: LoginIn, response: Response, conn=Depends(get_db)):
    """學號＋密碼登入：僅限示範模式的測試帳號。正式環境請使用政大信箱驗證碼。"""
    if not config.DEMO_MODE:
        raise ApiError(403, "PASSWORD_LOGIN_DISABLED", "請使用政大信箱驗證碼登入")
    user = conn.execute("SELECT * FROM users WHERE student_no = ?", (body.student_no.strip(),)).fetchone()
    if not user or not verify_password(body.password, user["password_hash"]):
        raise ApiError(401, "INVALID_CREDENTIALS", "學號或密碼錯誤")
    return issue_token(conn, response, user)


@router.get("/demo-accounts")
def demo_accounts(conn=Depends(get_db)):
    if not config.DEMO_MODE:
        return {"enabled": False, "accounts": []}
    nos = [a["student_no"] for a in DEMO_ACCOUNTS]
    placeholders = ",".join("?" for _ in nos)
    rows = conn.execute(
        f"SELECT user_id, student_no, name, role FROM users WHERE student_no IN ({placeholders})", nos
    ).fetchall()
    order = {no: i for i, no in enumerate(nos)}
    accounts = sorted((dict(r) for r in rows), key=lambda r: order[r["student_no"]])
    return {"enabled": True, "accounts": accounts}


@router.post("/demo-login")
def demo_login(body: DemoLoginIn, response: Response, conn=Depends(get_db)):
    """示範模式專用：一鍵切換測試帳號，方便測試超時檢舉、揪團等多人情境。"""
    if not config.DEMO_MODE:
        raise ApiError(403, "DEMO_DISABLED", "示範登入已停用")
    if body.student_no not in {a["student_no"] for a in DEMO_ACCOUNTS}:
        raise ApiError(403, "NOT_DEMO_ACCOUNT", "此帳號不是測試帳號")
    user = conn.execute("SELECT * FROM users WHERE student_no = ?", (body.student_no,)).fetchone()
    if not user:
        raise ApiError(404, "USER_NOT_FOUND", "找不到測試帳號，請先執行 seed")
    return issue_token(conn, response, user)


@router.post("/logout")
def logout(request: Request, response: Response, user=Depends(get_current_user), conn=Depends(get_db)):
    token = extract_token(request)
    if token:
        with transaction(conn):
            conn.execute("DELETE FROM auth_token WHERE token_hash = ?", (hash_token(token),))
    response.delete_cookie(config.COOKIE_NAME, path="/")
    return {"ok": True}

