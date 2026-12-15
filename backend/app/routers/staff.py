"""圖書館管理員端 API（/staff/ 頁面使用）。

- 共用帳號：帳密只來自環境變數 STAFF_USERNAME / STAFF_PASSWORD，不需註冊、不建立個別管理員帳號。
- 登入後發放 scope = 'staff' 的權杖（存在獨立 cookie），只能使用本檔的 API；
  學生端與館員後台的權杖也不能呼叫本檔的 API。
- 功能只有：檢舉案件列表、案件詳細、開始處理，以及處理中的兩種結果：
  確認釋出座位（已收走物品），或撤銷檢舉（被檢舉者已回座）。
"""
import hmac
import time
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from .. import clock, config, services
from ..db import get_db, transaction
from ..deps import extract_staff_token, require_staff
from ..errors import ApiError
from ..security import hash_token, new_token

router = APIRouter(prefix="/api/staff", tags=["staff"])

STAFF_ACCOUNT_NO = "STAFF-SHARED"          # 共用帳號在 users 中的識別（不可用密碼或信箱登入）
STAFF_ACCOUNT_NAME = "圖書館管理員（共用帳號）"

# 登入失敗次數（依 IP，記憶體內計算）：防止暴力猜測共用密碼
_failures: dict[str, list[float]] = {}


class StaffLoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ReleaseIn(BaseModel):
    confirm: bool = False     # 前端二次確認後才會送 true


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _recent_failures(ip: str) -> list[float]:
    window = config.STAFF_LOGIN_LOCK_MINUTES * 60
    now = time.monotonic()
    items = [t for t in _failures.get(ip, []) if now - t < window]
    _failures[ip] = items
    return items


def _staff_user(conn):
    row = conn.execute("SELECT * FROM users WHERE student_no = ?", (STAFF_ACCOUNT_NO,)).fetchone()
    if row:
        return row
    conn.execute(
        "INSERT INTO users(student_no, name, role, password_hash, created_at) VALUES (?, ?, 'admin', NULL, ?)",
        (STAFF_ACCOUNT_NO, STAFF_ACCOUNT_NAME, clock.iso(clock.now())))
    return conn.execute("SELECT * FROM users WHERE student_no = ?", (STAFF_ACCOUNT_NO,)).fetchone()


@router.post("/login")
def staff_login(body: StaffLoginIn, request: Request, response: Response, conn=Depends(get_db)):
    if not (config.STAFF_USERNAME and config.STAFF_PASSWORD):
        raise ApiError(503, "STAFF_LOGIN_NOT_CONFIGURED",
                       "管理員帳密尚未設定，請在伺服器設定 STAFF_USERNAME 與 STAFF_PASSWORD 環境變數")
    ip = _client_ip(request)
    if len(_recent_failures(ip)) >= config.STAFF_LOGIN_MAX_FAILURES:
        raise ApiError(429, "TOO_MANY_ATTEMPTS",
                       f"登入失敗次數過多，請 {config.STAFF_LOGIN_LOCK_MINUTES} 分鐘後再試")
    # compare_digest：比對時間不因內容不同而改變
    ok_user = hmac.compare_digest(body.username.strip().encode(), config.STAFF_USERNAME.encode())
    ok_pass = hmac.compare_digest(body.password.encode(), config.STAFF_PASSWORD.encode())
    if not (ok_user and ok_pass):
        _failures.setdefault(ip, []).append(time.monotonic())
        raise ApiError(401, "INVALID_CREDENTIALS", "帳號或密碼錯誤")
    _failures.pop(ip, None)

    token = new_token()
    now = clock.now()
    with transaction(conn):
        user = _staff_user(conn)
        conn.execute("DELETE FROM auth_token WHERE expires_at <= ?", (clock.iso(now),))
        conn.execute(
            "INSERT INTO auth_token(token_hash, user_id, created_at, expires_at, scope) VALUES (?, ?, ?, ?, 'staff')",
            (hash_token(token), user["user_id"], clock.iso(now),
             clock.iso(now + timedelta(hours=config.STAFF_TOKEN_TTL_HOURS))))
        services.log_action(conn, "admin_staff_login", actor_id=user["user_id"],
                            detail=f"管理員端登入（{ip}）", at=now)
    response.set_cookie(config.STAFF_COOKIE_NAME, token, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE, max_age=config.STAFF_TOKEN_TTL_HOURS * 3600, path="/")
    return {"token": token, "name": STAFF_ACCOUNT_NAME}


@router.post("/logout")
def staff_logout(request: Request, response: Response, conn=Depends(get_db)):
    token = extract_staff_token(request)
    if token:
        with transaction(conn):
            conn.execute("DELETE FROM auth_token WHERE token_hash = ? AND scope = 'staff'", (hash_token(token),))
    response.delete_cookie(config.STAFF_COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def staff_me(staff=Depends(require_staff)):
    return {"name": staff["name"], "away_limit_minutes": config.AWAY_LIMIT_MINUTES}


# ---------------------------------------------------------------- 檢舉案件

CASE_SELECT = """
    SELECT r.*,
           ss.user_id AS owner_id, ou.name AS owner_name, ou.student_no AS owner_student_no,
           ru.name AS reporter_name,
           pu.name AS processing_by_name, rv.name AS reviewer_name,
           ss.status AS session_status, ss.started_at AS session_started_at, ss.away_since,
           ss.ended_at AS session_ended_at, ss.end_reason,
           s.seat_id, s.seat_no, s.zone, s.floor, l.library_id, l.name AS library_name
    FROM report r
    JOIN seat_session ss ON ss.session_id = r.session_id
    JOIN users ou ON ou.user_id = ss.user_id
    JOIN users ru ON ru.user_id = r.reporter_id
    LEFT JOIN users pu ON pu.user_id = r.processing_by
    LEFT JOIN users rv ON rv.user_id = r.reviewed_by
    JOIN seat s ON s.seat_id = ss.seat_id
    JOIN library l ON l.library_id = s.library_id
"""

CASE_FILTER = {
    "pending": "r.status = 'pending' AND r.processing_started_at IS NULL",
    "processing": "r.status = 'pending' AND r.processing_started_at IS NOT NULL",
    "released": "r.status = 'upheld'",
    "revoked": "r.status = 'revoked'",
    "ended": "r.status IN ('cleared', 'closed')",
}


def describe_case(r, now) -> dict:
    status = services.case_status(r)
    away_seconds = None
    if r["session_status"] == "away" and r["away_since"]:
        away_seconds = max(0, int((now - clock.parse(r["away_since"])).total_seconds()))
    return {
        "report_id": r["report_id"],
        "case_status": status,
        "case_status_label": services.CASE_STATUS[status],
        "ended_reason": services.ENDED_REASON.get(r["status"]) if status == "ended" else
                        services.REVOKED_REASON if status == "revoked" else None,
        "reviewed_at": r["reviewed_at"] if status in ("released", "revoked") else None,
        "reviewed_by": r["reviewer_name"] if status in ("released", "revoked") else None,
        "created_at": r["created_at"],
        "processing_started_at": r["processing_started_at"],
        "processing_by": r["processing_by_name"],
        "released_at": r["released_at"],
        "released_by": r["reviewer_name"] if status == "released" else None,
        "reporter_note": r["reporter_note"],
        "reporter_name": r["reporter_name"],
        "seat": {"seat_id": r["seat_id"], "seat_no": r["seat_no"], "zone": r["zone"], "floor": r["floor"],
                 "library_id": r["library_id"], "library_name": r["library_name"]},
        "owner": {"name": r["owner_name"], "student_no": r["owner_student_no"]},
        "session": {"session_id": r["session_id"], "status": r["session_status"],
                    "started_at": r["session_started_at"], "away_since": r["away_since"],
                    "away_elapsed_seconds": away_seconds, "ended_at": r["session_ended_at"],
                    "end_reason": r["end_reason"]},
        "can_start": status == "pending",
        "can_release": status in ("pending", "processing") and r["session_status"] == "away",
        "can_revoke": status in ("pending", "processing") and r["session_status"] == "away",
    }


@router.get("/reports")
def staff_reports(status: str | None = Query(None, pattern="^(pending|processing|released|revoked|ended)$"),
                  library_id: int | None = None, limit: int = Query(300, ge=1, le=1000),
                  staff=Depends(require_staff), conn=Depends(get_db)):
    services.run_sweep(conn)
    now = clock.now()
    where, params = [], []
    if status:
        where.append(CASE_FILTER[status])
    if library_id:
        where.append("l.library_id = ?")
        params.append(library_id)
    sql = CASE_SELECT + (" WHERE " + " AND ".join(where) if where else "") + \
        " ORDER BY r.created_at DESC, r.report_id DESC LIMIT ?"
    rows = conn.execute(sql, (*params, limit)).fetchall()
    counts = {k: conn.execute(f"SELECT COUNT(*) FROM report r WHERE {v}").fetchone()[0]
              for k, v in CASE_FILTER.items()}
    return {"server_time": clock.iso(now), "counts": counts, "items": [describe_case(r, now) for r in rows]}


@router.get("/reports/{report_id}")
def staff_report_detail(report_id: int, staff=Depends(require_staff), conn=Depends(get_db)):
    services.run_sweep(conn)
    now = clock.now()
    r = conn.execute(CASE_SELECT + " WHERE r.report_id = ?", (report_id,)).fetchone()
    if not r:
        raise ApiError(404, "REPORT_NOT_FOUND", "找不到此檢舉案件")
    logs = conn.execute(
        "SELECT a.action, a.detail, a.created_at, u.name AS actor_name FROM activity_log a "
        "LEFT JOIN users u ON u.user_id = a.actor_id WHERE a.session_id = ? ORDER BY a.created_at, a.log_id",
        (r["session_id"],)).fetchall()
    return {"server_time": clock.iso(now), "case": describe_case(r, now), "logs": [dict(x) for x in logs]}


@router.post("/reports/{report_id}/start")
def staff_start(report_id: int, staff=Depends(require_staff), conn=Depends(get_db)):
    return services.staff_start_processing(conn, staff, report_id)


@router.post("/reports/{report_id}/release")
def staff_release(report_id: int, body: ReleaseIn, staff=Depends(require_staff), conn=Depends(get_db)):
    if not body.confirm:
        raise ApiError(422, "CONFIRM_REQUIRED", "請確認已完成現場檢查及物品處理後再釋出座位")
    return services.staff_release(conn, staff, report_id)


@router.post("/reports/{report_id}/revoke")
def staff_revoke(report_id: int, body: ReleaseIn, staff=Depends(require_staff), conn=Depends(get_db)):
    if not body.confirm:
        raise ApiError(422, "CONFIRM_REQUIRED", "請確認被檢舉者已回座後再撤銷檢舉")
    return services.staff_revoke(conn, staff, report_id)
