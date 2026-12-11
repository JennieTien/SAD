"""身分驗證 dependencies。使用者身分一律由登入權杖推導，絕不相信前端傳入的 user_id。"""
from fastapi import Depends, Request

from . import clock, config
from .db import get_db
from .errors import ApiError
from .security import hash_token


def extract_token(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return request.cookies.get(config.COOKIE_NAME)


def get_current_user(request: Request, conn=Depends(get_db)) -> dict:
    token = extract_token(request)
    if not token:
        raise ApiError(401, "UNAUTHORIZED", "請先登入")
    row = conn.execute(
        "SELECT u.* FROM auth_token t JOIN users u ON u.user_id = t.user_id "
        "WHERE t.token_hash = ? AND t.expires_at > ? AND t.scope = 'user'",   # 管理員端權杖不能用在這裡
        (hash_token(token), clock.iso(clock.now())),
    ).fetchone()
    if not row:
        raise ApiError(401, "UNAUTHORIZED", "登入已過期，請重新登入")
    return dict(row)


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise ApiError(403, "FORBIDDEN", "需要圖書館管理員權限")
    return user


# ---------------------------------------------------------------- 圖書館管理員端（共用帳號）

def extract_staff_token(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return request.cookies.get(config.STAFF_COOKIE_NAME)


def require_staff(request: Request, conn=Depends(get_db)) -> dict:
    """只接受管理員端登入取得的權杖（scope = 'staff'）；學生或館員後台的權杖一律拒絕。"""
    token = extract_staff_token(request)
    if not token:
        raise ApiError(401, "STAFF_UNAUTHORIZED", "請先登入管理員端")
    row = conn.execute(
        "SELECT u.* FROM auth_token t JOIN users u ON u.user_id = t.user_id "
        "WHERE t.token_hash = ? AND t.expires_at > ? AND t.scope = 'staff'",
        (hash_token(token), clock.iso(clock.now())),
    ).fetchone()
    if not row:
        raise ApiError(401, "STAFF_UNAUTHORIZED", "管理員端登入已過期，請重新登入")
    return dict(row)
