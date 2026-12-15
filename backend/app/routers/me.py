"""個人檔案相關 API：只能讀取「自己」的資料（身分來自登入權杖）。"""
from fastapi import APIRouter, Depends, Query

from .. import clock, config, services
from ..db import get_db, transaction
from ..deps import get_current_user
from ..errors import ApiError
from ..security import mask_student_no

router = APIRouter(prefix="/api/me", tags=["me"])


@router.get("")
def me(user=Depends(get_current_user), conn=Depends(get_db)):
    services.run_sweep(conn)
    fresh = conn.execute("SELECT * FROM users WHERE user_id = ?", (user["user_id"],)).fetchone()
    unread = conn.execute("SELECT COUNT(*) FROM notification WHERE user_id = ? AND read_at IS NULL",
                          (user["user_id"],)).fetchone()[0]
    return {
        "server_time": clock.iso(clock.now()),
        "user": {
            "user_id": fresh["user_id"],
            "name": fresh["name"],
            "student_no_masked": mask_student_no(fresh["student_no"]),
            "role": fresh["role"],
            "auth_provider": fresh["auth_provider"],
            "email": fresh["email"],
            "email_verified_at": fresh["email_verified_at"],
            "violation_count": fresh["violation_count"],
            "created_at": fresh["created_at"],
        },
        "current_seat": services.my_current_seat(conn, fresh),
        "report_results": services.my_recent_report_results(conn, fresh),
        "seat_released": services.my_recent_seat_release(conn, fresh),
        "unread_notifications": unread,
        "rules": {"away_limit_minutes": config.AWAY_LIMIT_MINUTES,
                  "demo_mode": config.DEMO_MODE},
    }


SEAT_ACTIONS = ("sit", "away", "return", "leave", "switch", "auto_release", "admin_release",
                "away_overdue", "reported", "flagged", "report_filed", "admin_revoke_report", "admin_confirm_report")


@router.get("/history")
def history(user=Depends(get_current_user), conn=Depends(get_db), limit: int = Query(200, ge=1, le=500)):
    rows = conn.execute(
        f"""
        SELECT a.log_id, a.action, a.detail, a.created_at, a.session_id,
               s.seat_no, l.name AS library_name, l.library_id,
               actor.name AS actor_name, actor.role AS actor_role
        FROM activity_log a
        LEFT JOIN seat s ON s.seat_id = a.seat_id
        LEFT JOIN library l ON l.library_id = s.library_id
        LEFT JOIN users actor ON actor.user_id = a.actor_id
        WHERE a.user_id = ? AND a.action IN ({",".join("?" for _ in SEAT_ACTIONS)})
        ORDER BY a.created_at DESC, a.log_id DESC
        LIMIT ?
        """,
        (user["user_id"], *SEAT_ACTIONS, limit),
    ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/reports")
def my_reports(user=Depends(get_current_user), conn=Depends(get_db)):
    rows = conn.execute(
        """
        SELECT r.report_id, r.session_id, r.created_at, r.status,
               r.review_action, r.review_note, r.reviewed_at,
               s.seat_no, l.name AS library_name, l.library_id, ss.status AS session_status,
               (SELECT COUNT(*) FROM report r2 WHERE r2.session_id = r.session_id) AS total_reports
        FROM report r
        JOIN seat_session ss ON ss.session_id = r.session_id
        JOIN seat s ON s.seat_id = ss.seat_id
        JOIN library l ON l.library_id = s.library_id
        WHERE r.reporter_id = ?
        ORDER BY r.created_at DESC, r.report_id DESC
        """,
        (user["user_id"],),
    ).fetchall()
    # 被檢舉紀錄：只回傳處理結果，不透露檢舉人身分與補充說明
    received = conn.execute(
        """
        SELECT r.report_id, r.session_id, r.created_at, r.status, r.reviewed_at,
               s.seat_no, l.name AS library_name, l.library_id
        FROM report r
        JOIN seat_session ss ON ss.session_id = r.session_id
        JOIN seat s ON s.seat_id = ss.seat_id
        JOIN library l ON l.library_id = s.library_id
        WHERE ss.user_id = ?
        ORDER BY r.created_at DESC, r.report_id DESC
        """,
        (user["user_id"],),
    ).fetchall()
    return {"items": [dict(r) for r in rows], "received": [dict(r) for r in received]}


@router.get("/violations")
def my_violations(user=Depends(get_current_user), conn=Depends(get_db)):
    services.run_sweep(conn)
    rows = conn.execute(
        """
        SELECT v.violation_id, v.created_at, v.reason, v.revoked_at, v.session_id,
               s.seat_no, l.name AS library_name, ss.started_at, ss.ended_at, ss.end_reason
        FROM violation v
        JOIN seat_session ss ON ss.session_id = v.session_id
        JOIN seat s ON s.seat_id = ss.seat_id
        JOIN library l ON l.library_id = s.library_id
        WHERE v.user_id = ?
        ORDER BY v.created_at DESC, v.violation_id DESC
        """,
        (user["user_id"],),
    ).fetchall()
    count = conn.execute("SELECT violation_count FROM users WHERE user_id = ?", (user["user_id"],)).fetchone()[0]
    return {"violation_count": count, "items": [dict(r) for r in rows]}


@router.get("/notifications")
def notifications(user=Depends(get_current_user), conn=Depends(get_db), limit: int = Query(50, ge=1, le=200)):
    rows = conn.execute(
        "SELECT * FROM notification WHERE user_id = ? ORDER BY created_at DESC, notification_id DESC LIMIT ?",
        (user["user_id"], limit)).fetchall()
    unread = conn.execute("SELECT COUNT(*) FROM notification WHERE user_id = ? AND read_at IS NULL",
                          (user["user_id"],)).fetchone()[0]
    return {"unread": unread, "items": [dict(r) for r in rows]}


@router.post("/notifications/{notification_id}/read")
def read_notification(notification_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    with transaction(conn):
        cur = conn.execute(
            "UPDATE notification SET read_at = COALESCE(read_at, ?) WHERE notification_id = ? AND user_id = ?",
            (clock.iso(clock.now()), notification_id, user["user_id"]))
        if cur.rowcount == 0:
            raise ApiError(404, "NOTIFICATION_NOT_FOUND", "找不到此通知")
    return {"ok": True}


@router.post("/notifications/read-all")
def read_all(user=Depends(get_current_user), conn=Depends(get_db)):
    with transaction(conn):
        conn.execute("UPDATE notification SET read_at = ? WHERE user_id = ? AND read_at IS NULL",
                     (clock.iso(clock.now()), user["user_id"]))
    return {"ok": True}
