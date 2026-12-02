"""模擬登入。

正式版規劃串接政大校務單一登入（SSO）：
users.auth_provider 已預留 'nccu_sso'，SSO 回呼後只要依學號找到／建立使用者，
再呼叫 issue_token() 發放同樣的權杖即可，其餘 API 不需修改。
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from .. import clock, config
from ..db import get_db, transaction
from ..deps import extract_token, get_current_user
from ..errors import ApiError
from ..security import hash_token, new_token, verify_password
from ..seed import DEMO_ACCOUNTS

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    student_no: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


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


@router.post("/login")
def login(body: LoginIn, response: Response, conn=Depends(get_db)):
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
    """示範模式專用：一鍵切換測試帳號，方便測試雙人檢舉等多人情境。"""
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


@router.get("/sso/nccu")
def nccu_sso():
    # 尚未實作：需要學校核發的 SSO client 設定
    raise ApiError(501, "NOT_IMPLEMENTED", "政大 SSO 尚未串接，原型階段請使用模擬登入")
