"""館員管理後台 API（僅 role = admin）。"""
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import clock, config, services
from ..db import get_db
from ..deps import require_admin
from ..errors import ApiError

router = APIRouter(prefix="/api/admin", tags=["admin"])


class ReviewIn(BaseModel):
    action: Literal["confirm", "revoke"]
    note: str | None = Field(default=None, max_length=500)


class ReleaseIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)
    record_violation: bool = False


@router.get("/seats")
def admin_seats(library_id: int | None = None, admin=Depends(require_admin), conn=Depends(get_db)):
    services.run_sweep(conn)
    libs = services.library_summaries(conn)
    if library_id is not None and not any(l["library_id"] == library_id for l in libs):
        raise ApiError(404, "LIBRARY_NOT_FOUND", "找不到此圖書館")
    targets = [l for l in libs if library_id is None or l["library_id"] == library_id]
    # 座位上千個，內容都是基本型別：直接輸出 JSON，略過 FastAPI 逐欄轉換
    return JSONResponse({
        "server_time": clock.iso(clock.now()),
        "demo_mode": config.DEMO_MODE,
        "libraries": [
            {**l, "seats": services.seats_for_library(conn, l["library_id"], admin, include_users=True)}
            for l in targets
        ],
    })


@router.post("/seats/{seat_id}/release")
def release_seat(seat_id: int, body: ReleaseIn, admin=Depends(require_admin), conn=Depends(get_db)):
    return services.admin_release(conn, admin, seat_id, reason=body.reason, record_violation=body.record_violation)


REPORT_SELECT = """
    SELECT r.report_id, r.session_id, r.created_at, r.status, r.threshold_reached,
           r.review_action, r.review_note, r.reviewed_at,
           rv.name AS reviewer_name,
           ss.user_id AS owner_id, ou.name AS owner_name, ou.student_no AS owner_student_no,
           r.reporter_id, ru.name AS reporter_name, ru.student_no AS reporter_student_no,
           s.seat_id, s.seat_no, l.library_id, l.name AS library_name,
           ss.status AS session_status, ss.away_since, ss.deadline, ss.end_reason,
           (SELECT COUNT(DISTINCT r2.reporter_id) FROM report r2
             WHERE r2.session_id = r.session_id AND r2.status IN ('pending', 'escalated')) AS active_report_count
    FROM report r
    JOIN seat_session ss ON ss.session_id = r.session_id
    JOIN users ou ON ou.user_id = ss.user_id
    JOIN users ru ON ru.user_id = r.reporter_id
    LEFT JOIN users rv ON rv.user_id = r.reviewed_by
    JOIN seat s ON s.seat_id = ss.seat_id
    JOIN library l ON l.library_id = s.library_id
"""


@router.get("/reports")
def admin_reports(status: str | None = None, library_id: int | None = None,
                  limit: int = Query(300, ge=1, le=1000), admin=Depends(require_admin), conn=Depends(get_db)):
    services.run_sweep(conn)
    where, params = [], []
    if status:
        where.append("r.status = ?")
        params.append(status)
    if library_id:
        where.append("l.library_id = ?")
        params.append(library_id)
    sql = REPORT_SELECT + (" WHERE " + " AND ".join(where) if where else "") + \
        " ORDER BY r.created_at DESC, r.report_id DESC LIMIT ?"
    rows = conn.execute(sql, (*params, limit)).fetchall()
    return {"server_time": clock.iso(clock.now()), "report_threshold": config.REPORT_THRESHOLD,
            "items": [dict(r) for r in rows]}


@router.get("/reports/{report_id}")
def admin_report_detail(report_id: int, admin=Depends(require_admin), conn=Depends(get_db)):
    services.run_sweep(conn)
    r = conn.execute(REPORT_SELECT + " WHERE r.report_id = ?", (report_id,)).fetchone()
    if not r:
        raise ApiError(404, "REPORT_NOT_FOUND", "找不到此檢舉")
    siblings = conn.execute(REPORT_SELECT + " WHERE r.session_id = ? ORDER BY r.created_at, r.report_id",
                            (r["session_id"],)).fetchall()
    violation = conn.execute("SELECT * FROM violation WHERE session_id = ?", (r["session_id"],)).fetchone()
    logs = conn.execute(
        "SELECT a.*, u.name AS actor_name FROM activity_log a LEFT JOIN users u ON u.user_id = a.actor_id "
        "WHERE a.session_id = ? ORDER BY a.created_at, a.log_id", (r["session_id"],)).fetchall()
    session = services.get_session(conn, r["session_id"])
    return {
        "server_time": clock.iso(clock.now()),
        "report": dict(r),
        "session": {**dict(session), **services.describe_session(
            session, now=clock.now(), viewer_id=admin["user_id"], viewer_role="admin",
            report_count=services.active_report_count(conn, session["session_id"]))},
        "session_reports": [dict(x) for x in siblings],
        "violation": dict(violation) if violation else None,
        "logs": [dict(x) for x in logs],
    }


@router.post("/reports/{report_id}/review")
def review_report(report_id: int, body: ReviewIn, admin=Depends(require_admin), conn=Depends(get_db)):
    return services.admin_review(conn, admin, report_id, body.action, body.note)


@router.get("/logs")
def admin_logs(limit: int = Query(200, ge=1, le=1000), admin=Depends(require_admin), conn=Depends(get_db)):
    rows = conn.execute(
        r"""
        SELECT a.log_id, a.action, a.detail, a.created_at, a.session_id,
               actor.name AS actor_name, owner.name AS owner_name, owner.student_no AS owner_student_no,
               s.seat_no, l.name AS library_name
        FROM activity_log a
        LEFT JOIN users actor ON actor.user_id = a.actor_id
        LEFT JOIN users owner ON owner.user_id = a.user_id
        LEFT JOIN seat s ON s.seat_id = a.seat_id
        LEFT JOIN library l ON l.library_id = s.library_id
        WHERE a.action LIKE 'admin\_%' ESCAPE '\'
        ORDER BY a.created_at DESC, a.log_id DESC LIMIT ?
        """, (limit,)).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/statistics")
def statistics(days: int = Query(7, ge=1, le=60), admin=Depends(require_admin), conn=Depends(get_db)):
    services.run_sweep(conn)
    now = clock.now()
    offset = f"+{config.LOCAL_TZ_OFFSET_HOURS} hours"
    local_today = (now + timedelta(hours=config.LOCAL_TZ_OFFSET_HOURS)).date()
    day_list = [(local_today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    since = clock.iso(now - timedelta(days=days + 1))

    libraries = services.library_summaries(conn)
    daily = {d: {l["library_id"]: 0 for l in libraries} for d in day_list}
    for d, lib_id, cnt in conn.execute(
        """
        SELECT date(ss.started_at, ?) AS d, s.library_id, COUNT(*)
        FROM seat_session ss JOIN seat s ON s.seat_id = ss.seat_id
        WHERE ss.started_at >= ? GROUP BY 1, 2
        """, (offset, since)).fetchall():
        if d in daily:
            daily[d][lib_id] = cnt

    def scalar(sql, *params):
        return conn.execute(sql, params).fetchone()[0]

    per_lib = {l["library_id"]: {"reports": 0, "violations": 0, "overdue": 0} for l in libraries}
    for lib_id, cnt in conn.execute(
        "SELECT s.library_id, COUNT(*) FROM report r JOIN seat_session ss ON ss.session_id = r.session_id "
        "JOIN seat s ON s.seat_id = ss.seat_id GROUP BY 1").fetchall():
        per_lib[lib_id]["reports"] = cnt
    for lib_id, cnt in conn.execute(
        "SELECT s.library_id, COUNT(*) FROM violation v JOIN seat_session ss ON ss.session_id = v.session_id "
        "JOIN seat s ON s.seat_id = ss.seat_id WHERE v.revoked_at IS NULL GROUP BY 1").fetchall():
        per_lib[lib_id]["violations"] = cnt
    for lib_id, cnt in conn.execute(
        "SELECT s.library_id, COUNT(*) FROM activity_log a JOIN seat s ON s.seat_id = a.seat_id "
        "WHERE a.action = 'away_overdue' GROUP BY 1").fetchall():
        per_lib[lib_id]["overdue"] = cnt

    today = local_today.isoformat()
    return {
        "server_time": clock.iso(now),
        "libraries": [{**l, **per_lib[l["library_id"]]} for l in libraries],
        "daily_sits": [{"date": d, "by_library": daily[d], "total": sum(daily[d].values())} for d in day_list],
        "totals": {
            "seats": sum(l["total_seats"] for l in libraries),
            "available": sum(l["available"] for l in libraries),
            "in_use": sum(l["total_seats"] - l["available"] for l in libraries),
            "today_sits": sum(daily[today].values()) if today in daily else 0,
            "away_overdue": scalar("SELECT COUNT(*) FROM activity_log WHERE action = 'away_overdue'"),
            "reports_total": scalar("SELECT COUNT(*) FROM report"),
            # 成立檢舉：達到雙人門檻且未被撤銷
            "reports_established": scalar(
                "SELECT COUNT(*) FROM report WHERE threshold_reached = 1 AND status <> 'revoked'"),
            "reports_revoked": scalar("SELECT COUNT(*) FROM report WHERE status = 'revoked'"),
            "reports_open": scalar("SELECT COUNT(*) FROM report WHERE status IN ('pending', 'escalated')"),
            "violations_total": scalar("SELECT COUNT(*) FROM violation WHERE revoked_at IS NULL"),
            "violations_revoked": scalar("SELECT COUNT(*) FROM violation WHERE revoked_at IS NOT NULL"),
            "auto_releases": scalar("SELECT COUNT(*) FROM seat_session WHERE end_reason = 'auto_release'"),
        },
    }
