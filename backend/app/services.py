"""核心商業邏輯。

所有會改變狀態的函式都在 db.transaction()（BEGIN IMMEDIATE）內執行，
並且在動作前先呼叫 sweep()，確保逾時的座位一定先被處理，
不會因為排程尚未執行而讓使用者在期限後「回座成功」。
"""
import sqlite3
from datetime import timedelta

from . import clock, config
from .db import transaction
from .errors import ApiError

ACTIVE_STATUSES = ("occupied", "away", "flagged")
COUNTED_REPORT_STATUSES = ("pending", "escalated")


# ---------------------------------------------------------------------------
# 共用工具
# ---------------------------------------------------------------------------

def log_action(conn, action, *, user_id=None, actor_id=None, session_id=None, seat_id=None,
               detail=None, at=None):
    conn.execute(
        "INSERT INTO activity_log(user_id, actor_id, session_id, seat_id, action, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_id, actor_id, session_id, seat_id, action, detail, clock.iso(at or clock.now())),
    )


def notify(conn, user_id, ntype, title, body, at=None):
    conn.execute(
        "INSERT INTO notification(user_id, type, title, body, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, ntype, title, body, clock.iso(at or clock.now())),
    )


SESSION_SELECT = """
    SELECT ss.*, s.seat_no, s.library_id, l.name AS library_name
    FROM seat_session ss
    JOIN seat s ON s.seat_id = ss.seat_id
    JOIN library l ON l.library_id = s.library_id
"""


def get_session(conn, session_id):
    return conn.execute(SESSION_SELECT + " WHERE ss.session_id = ?", (session_id,)).fetchone()


def get_active_session_for_user(conn, user_id):
    return conn.execute(SESSION_SELECT + " WHERE ss.user_id = ? AND ss.status <> 'ended'", (user_id,)).fetchone()


def get_active_session_for_seat(conn, seat_id):
    return conn.execute(SESSION_SELECT + " WHERE ss.seat_id = ? AND ss.status <> 'ended'", (seat_id,)).fetchone()


def seat_label(row) -> str:
    return f"{row['library_name']} {row['seat_no']} 號座位"


def active_report_count(conn, session_id) -> int:
    return conn.execute(
        "SELECT COUNT(DISTINCT reporter_id) FROM report WHERE session_id = ? AND status IN ('pending', 'escalated')",
        (session_id,),
    ).fetchone()[0]


def _require_student(user):
    if user["role"] != "student":
        raise ApiError(403, "STUDENT_ONLY", "此操作僅限學生帳號使用")


def _end_session(conn, session, reason, *, actor_id, now, report_status="closed", detail=None):
    cur = conn.execute(
        "UPDATE seat_session SET status = 'ended', ended_at = ?, end_reason = ? "
        "WHERE session_id = ? AND status <> 'ended'",
        (clock.iso(now), reason, session["session_id"]),
    )
    if cur.rowcount != 1:
        raise ApiError(409, "SESSION_ENDED", "此座位紀錄已經結束")
    conn.execute(
        "UPDATE report SET status = ? WHERE session_id = ? AND status IN ('pending', 'escalated')",
        (report_status, session["session_id"]),
    )
    log_action(conn, reason, user_id=session["user_id"], actor_id=actor_id,
               session_id=session["session_id"], seat_id=session["seat_id"], detail=detail, at=now)


# ---------------------------------------------------------------------------
# 排程：暫離超時通知、待回座逾時自動釋出
# ---------------------------------------------------------------------------

def _sweep_conditions(now):
    away_limit = clock.iso(now - timedelta(minutes=config.AWAY_LIMIT_MINUTES))
    return away_limit, clock.iso(now)


def needs_sweep(conn, now=None) -> bool:
    away_limit, now_iso = _sweep_conditions(now or clock.now())
    row = conn.execute(
        "SELECT 1 FROM seat_session WHERE (status = 'flagged' AND deadline <= ?) "
        "OR (status = 'away' AND overdue_notified = 0 AND away_since <= ?) LIMIT 1",
        (now_iso, away_limit),
    ).fetchone()
    return row is not None


def sweep(conn, now=None) -> dict:
    """必須在交易內呼叫。回傳處理數量。"""
    now = now or clock.now()
    away_limit, now_iso = _sweep_conditions(now)
    result = {"overdue_marked": 0, "auto_released": 0}

    # 1) 暫離超過 30 分鐘：標記為可檢舉並通知使用者（只通知一次）
    overdue = conn.execute(
        SESSION_SELECT + " WHERE ss.status = 'away' AND ss.overdue_notified = 0 AND ss.away_since <= ?",
        (away_limit,),
    ).fetchall()
    for s in overdue:
        conn.execute("UPDATE seat_session SET overdue_notified = 1 WHERE session_id = ?", (s["session_id"],))
        overdue_at = clock.parse(s["away_since"]) + timedelta(minutes=config.AWAY_LIMIT_MINUTES)
        log_action(conn, "away_overdue", user_id=s["user_id"], session_id=s["session_id"],
                   seat_id=s["seat_id"], at=overdue_at)
        notify(conn, s["user_id"], "away_overdue", "暫離已超過 30 分鐘",
               f"你在{seat_label(s)}的暫離時間已超過 {config.AWAY_LIMIT_MINUTES} 分鐘，"
               f"其他同學現在可以提出檢舉，請儘快返回座位。", at=now)
        result["overdue_marked"] += 1

    # 2) 待回座超過 15 分鐘：自動釋出 + 違規 +1
    expired = conn.execute(
        SESSION_SELECT + " WHERE ss.status = 'flagged' AND ss.deadline <= ?", (now_iso,)
    ).fetchall()
    for s in expired:
        _end_session(conn, s, "auto_release", actor_id=None, now=now, report_status="upheld",
                     detail=f"{config.RETURN_DEADLINE_MINUTES} 分鐘內未回座，違規 +1")
        conn.execute(
            "INSERT INTO violation(session_id, user_id, created_at, reason) VALUES (?, ?, ?, ?)",
            (s["session_id"], s["user_id"], clock.iso(now),
             f"經 {config.REPORT_THRESHOLD} 位同學檢舉後，{config.RETURN_DEADLINE_MINUTES} 分鐘內未返回座位，系統自動釋出"),
        )
        notify(conn, s["user_id"], "auto_release", "座位已被系統釋出",
               f"你在{seat_label(s)}的座位因超過 {config.RETURN_DEADLINE_MINUTES} 分鐘未返回，"
               f"已由系統自動釋出，違規次數 +1。", at=now)
        result["auto_released"] += 1
    return result


def run_sweep(conn, now=None) -> dict:
    """在交易外呼叫：只有真的需要處理時才取得寫入鎖。"""
    if not needs_sweep(conn, now):
        return {"overdue_marked": 0, "auto_released": 0}
    with transaction(conn):
        return sweep(conn, now)


# ---------------------------------------------------------------------------
# 座位狀態序列化
# ---------------------------------------------------------------------------

def describe_session(row, *, now, viewer_id=None, viewer_role="student", i_reported=False,
                     report_count=0) -> dict:
    """將 session 資料轉為前端使用的狀態（剩餘秒數皆由後端計算）。"""
    status = row["status"] if row["status"] else "available"
    info = {
        "status": status,
        "session_id": row["session_id"],
        "started_at": row["started_at"],
        "is_mine": viewer_id is not None and row["user_id"] == viewer_id,
        "report_count": report_count,
        "report_threshold": config.REPORT_THRESHOLD,
        "i_reported": bool(i_reported),
        "away_since": None,
        "away_elapsed_seconds": None,
        "away_remaining_seconds": None,
        "is_overdue": False,
        "flagged_at": None,
        "deadline": None,
        "deadline_remaining_seconds": None,
        "can_report": False,
    }
    if status == "available":
        return info
    limit = config.AWAY_LIMIT_MINUTES * 60
    if status in ("away", "flagged") and row["away_since"]:
        elapsed = int((now - clock.parse(row["away_since"])).total_seconds())
        info.update(
            away_since=row["away_since"],
            away_elapsed_seconds=max(0, elapsed),
            away_remaining_seconds=max(0, limit - elapsed),
            is_overdue=elapsed >= limit,
        )
    if status == "flagged":
        info.update(
            flagged_at=row["flagged_at"],
            deadline=row["deadline"],
            deadline_remaining_seconds=max(0, int((clock.parse(row["deadline"]) - now).total_seconds())),
        )
    info["can_report"] = (
        viewer_role == "student"
        and status == "away"
        and info["is_overdue"]
        and not info["is_mine"]
        and not info["i_reported"]
    )
    return info


def seats_for_library(conn, library_id, viewer, *, include_users=False) -> list[dict]:
    now = clock.now()
    rows = conn.execute(
        """
        SELECT s.seat_id, s.seat_no, s.zone, s.pos_row, s.pos_col, s.qr_token,
               ss.session_id, ss.user_id, ss.status, ss.started_at, ss.away_since,
               ss.flagged_at, ss.deadline,
               u.name AS user_name, u.student_no AS user_student_no,
               (SELECT COUNT(DISTINCT r.reporter_id) FROM report r
                 WHERE r.session_id = ss.session_id AND r.status IN ('pending', 'escalated')) AS report_count,
               EXISTS (SELECT 1 FROM report r
                 WHERE r.session_id = ss.session_id AND r.reporter_id = ?) AS i_reported
        FROM seat s
        LEFT JOIN seat_session ss ON ss.seat_id = s.seat_id AND ss.status <> 'ended'
        LEFT JOIN users u ON u.user_id = ss.user_id
        WHERE s.library_id = ? AND s.is_active = 1
        ORDER BY s.pos_row, s.pos_col
        """,
        (viewer["user_id"], library_id),
    ).fetchall()
    seats = []
    for r in rows:
        item = {
            "seat_id": r["seat_id"],
            "seat_no": r["seat_no"],
            "zone": r["zone"],
            "pos_row": r["pos_row"],
            "pos_col": r["pos_col"],
            **describe_session(r, now=now, viewer_id=viewer["user_id"], viewer_role=viewer["role"],
                               i_reported=r["i_reported"], report_count=r["report_count"] or 0),
        }
        # QR token 平時只提供給館員（列印 QR Code）；示範模式下開放給學生模擬掃碼
        if include_users or config.DEMO_MODE:
            item["qr_token"] = r["qr_token"]
        if include_users and r["user_id"]:
            item["user"] = {"user_id": r["user_id"], "name": r["user_name"], "student_no": r["user_student_no"]}
        seats.append(item)
    return seats


def library_summaries(conn) -> list[dict]:
    now = clock.now()
    away_limit = clock.iso(now - timedelta(minutes=config.AWAY_LIMIT_MINUTES))
    libs = conn.execute("SELECT * FROM library ORDER BY sort_order, library_id").fetchall()
    seat_counts = dict(conn.execute(
        "SELECT library_id, COUNT(*) FROM seat WHERE is_active = 1 GROUP BY library_id").fetchall())
    status_counts = {}
    for lib_id, status, overdue, cnt in conn.execute(
        """
        SELECT s.library_id, ss.status, (ss.status = 'away' AND ss.away_since <= ?) AS overdue, COUNT(*)
        FROM seat_session ss JOIN seat s ON s.seat_id = ss.seat_id
        WHERE ss.status <> 'ended' AND s.is_active = 1
        GROUP BY 1, 2, 3
        """,
        (away_limit,),
    ).fetchall():
        d = status_counts.setdefault(lib_id, {"occupied": 0, "away": 0, "flagged": 0, "overdue": 0})
        d[status] += cnt
        if overdue:
            d["overdue"] += cnt
    result = []
    for lib in libs:
        total = seat_counts.get(lib["library_id"], 0)
        c = status_counts.get(lib["library_id"], {"occupied": 0, "away": 0, "flagged": 0, "overdue": 0})
        in_use = c["occupied"] + c["away"] + c["flagged"]
        result.append({
            "library_id": lib["library_id"],
            "code": lib["code"],
            "name": lib["name"],
            "total_seats": total,
            "layout_cols": lib["layout_cols"],
            "available": total - in_use,
            "occupied": c["occupied"],
            "away": c["away"],
            "away_overdue": c["overdue"],
            "flagged": c["flagged"],
            "utilization": round(in_use / total, 4) if total else 0,
            # 人流量：實際在館內的人（使用中）÷ 座位數；暫離與待回座的人不在座位上，不計入
            "crowd_rate": round(c["occupied"] / total, 4) if total else 0,
        })
    return result


def my_current_seat(conn, user) -> dict | None:
    s = get_active_session_for_user(conn, user["user_id"])
    if not s:
        return None
    info = describe_session(s, now=clock.now(), viewer_id=user["user_id"], viewer_role=user["role"],
                            report_count=active_report_count(conn, s["session_id"]))
    info.update(seat_id=s["seat_id"], seat_no=s["seat_no"], library_id=s["library_id"],
                library_name=s["library_name"])
    return info


# ---------------------------------------------------------------------------
# 入座（含一人一席、換座、QR）
# ---------------------------------------------------------------------------

def sit(conn, user, *, seat_id=None, qr_token=None, confirm_switch=False) -> dict:
    _require_student(user)
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        if qr_token:
            seat = conn.execute(
                "SELECT s.*, l.name AS library_name FROM seat s JOIN library l ON l.library_id = s.library_id "
                "WHERE s.qr_token = ? AND s.is_active = 1", (qr_token,)).fetchone()
        else:
            seat = conn.execute(
                "SELECT s.*, l.name AS library_name FROM seat s JOIN library l ON l.library_id = s.library_id "
                "WHERE s.seat_id = ? AND s.is_active = 1", (seat_id,)).fetchone()
        if not seat:
            raise ApiError(404, "SEAT_NOT_FOUND", "找不到此座位")

        occupant = get_active_session_for_seat(conn, seat["seat_id"])
        if occupant:
            if occupant["user_id"] == user["user_id"]:
                raise ApiError(409, "ALREADY_SEATED_HERE", "你已經在使用這個座位")
            raise ApiError(409, "SEAT_TAKEN", "此座位已有人使用")

        current = get_active_session_for_user(conn, user["user_id"])
        if current:
            if not confirm_switch:
                raise ApiError(
                    409, "SWITCH_REQUIRED",
                    f"你目前已經在{seat_label(current)}，是否要釋出原座位並改為使用"
                    f"{seat['library_name']} {seat['seat_no']} 號座位？",
                    current_seat={"session_id": current["session_id"], "seat_id": current["seat_id"],
                                  "seat_no": current["seat_no"], "library_id": current["library_id"],
                                  "library_name": current["library_name"], "status": current["status"]},
                )
            _end_session(conn, current, "switch", actor_id=user["user_id"], now=now,
                         detail=f"改為使用{seat['library_name']} {seat['seat_no']} 號座位")

        try:
            cur = conn.execute(
                "INSERT INTO seat_session(user_id, seat_id, status, started_at) VALUES (?, ?, 'occupied', ?)",
                (user["user_id"], seat["seat_id"], clock.iso(now)),
            )
        except sqlite3.IntegrityError:
            # 資料庫層最後防線：同時搶位時只有一筆能寫入；整筆交易回滾，原座位保留
            raise ApiError(409, "SEAT_TAKEN", "此座位剛剛已被其他同學使用")
        session_id = cur.lastrowid
        log_action(conn, "sit", user_id=user["user_id"], actor_id=user["user_id"], session_id=session_id,
                   seat_id=seat["seat_id"], detail="QR Code 入座" if qr_token else None, at=now)
    return {
        "session_id": session_id,
        "seat_id": seat["seat_id"],
        "seat_no": seat["seat_no"],
        "library_id": seat["library_id"],
        "library_name": seat["library_name"],
        "switched_from": ({"library_name": current["library_name"], "seat_no": current["seat_no"]}
                          if current else None),
    }


def _get_own_active_session(conn, user, session_id):
    s = get_session(conn, session_id)
    if not s or s["status"] == "ended":
        raise ApiError(404, "SESSION_NOT_FOUND", "找不到有效的座位紀錄")
    if s["user_id"] != user["user_id"]:
        raise ApiError(403, "NOT_OWNER", "這不是你的座位")
    return s


def go_away(conn, user, session_id) -> dict:
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        s = _get_own_active_session(conn, user, session_id)
        if s["status"] != "occupied":
            raise ApiError(409, "INVALID_STATE", "目前狀態無法暫離")
        conn.execute(
            "UPDATE seat_session SET status = 'away', away_since = ?, overdue_notified = 0 WHERE session_id = ?",
            (clock.iso(now), session_id),
        )
        log_action(conn, "away", user_id=user["user_id"], actor_id=user["user_id"], session_id=session_id,
                   seat_id=s["seat_id"], at=now)
    return {"session_id": session_id, "status": "away", "away_since": clock.iso(now),
            "away_remaining_seconds": config.AWAY_LIMIT_MINUTES * 60}


def return_to_seat(conn, user, session_id) -> dict:
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)  # 若已超過回座期限，這裡會先被系統釋出
        s = get_session(conn, session_id)
        if s and s["user_id"] == user["user_id"] and s["status"] == "ended" and s["end_reason"] == "auto_release":
            raise ApiError(409, "DEADLINE_PASSED", "已超過 15 分鐘回座期限，座位已由系統釋出")
        s = _get_own_active_session(conn, user, session_id)
        if s["status"] == "occupied":
            raise ApiError(409, "INVALID_STATE", "你目前不在暫離狀態")
        was_flagged = s["status"] == "flagged"
        away_seconds = int((now - clock.parse(s["away_since"])).total_seconds())
        conn.execute(
            "UPDATE seat_session SET status = 'occupied', away_since = NULL, overdue_notified = 0, "
            "flagged_at = NULL, deadline = NULL WHERE session_id = ?",
            (session_id,),
        )
        # 回座後本次暫離的檢舉全部解除（保留紀錄，狀態改為 cleared）
        cleared = conn.execute(
            "UPDATE report SET status = 'cleared' WHERE session_id = ? AND status IN ('pending', 'escalated')",
            (session_id,),
        ).rowcount
        detail = f"暫離 {away_seconds // 60} 分 {away_seconds % 60} 秒"
        if was_flagged:
            detail += "；於回座期限內返回，檢舉已解除"
        elif cleared:
            detail += f"；{cleared} 筆檢舉已解除"
        log_action(conn, "return", user_id=user["user_id"], actor_id=user["user_id"], session_id=session_id,
                   seat_id=s["seat_id"], detail=detail, at=now)
    return {"session_id": session_id, "status": "occupied", "was_flagged": was_flagged, "reports_cleared": cleared}


def leave(conn, user, session_id) -> dict:
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        s = get_session(conn, session_id)
        if s and s["user_id"] == user["user_id"] and s["status"] == "ended" and s["end_reason"] == "auto_release":
            raise ApiError(409, "DEADLINE_PASSED", "座位已由系統釋出")
        s = _get_own_active_session(conn, user, session_id)
        _end_session(conn, s, "leave", actor_id=user["user_id"], now=now)
    return {"session_id": session_id, "status": "ended"}


# ---------------------------------------------------------------------------
# 檢舉
# ---------------------------------------------------------------------------

def file_report(conn, user, session_id) -> dict:
    _require_student(user)
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        s = get_session(conn, session_id)
        if not s or s["status"] == "ended":
            raise ApiError(404, "SESSION_NOT_FOUND", "找不到有效的座位紀錄")
        if s["user_id"] == user["user_id"]:
            raise ApiError(403, "SELF_REPORT", "不能檢舉自己的座位")
        already = conn.execute("SELECT 1 FROM report WHERE session_id = ? AND reporter_id = ?",
                               (session_id, user["user_id"])).fetchone()
        if already:
            raise ApiError(409, "DUPLICATE_REPORT", "你已經檢舉過這筆座位紀錄")
        if s["status"] == "flagged":
            raise ApiError(409, "ALREADY_FLAGGED", "此座位已達檢舉門檻，正在等待使用者回座")
        if s["status"] != "away":
            raise ApiError(422, "NOT_AWAY", "此座位目前有人使用，並非暫離狀態")
        elapsed = (now - clock.parse(s["away_since"])).total_seconds()
        if elapsed < config.AWAY_LIMIT_MINUTES * 60:
            remain = int(config.AWAY_LIMIT_MINUTES * 60 - elapsed)
            raise ApiError(422, "NOT_OVERDUE",
                           f"暫離尚未超過 {config.AWAY_LIMIT_MINUTES} 分鐘，還需 {remain // 60} 分 {remain % 60} 秒才能檢舉",
                           remaining_seconds=remain)
        try:
            cur = conn.execute(
                "INSERT INTO report(session_id, reporter_id, created_at, status) VALUES (?, ?, ?, 'pending')",
                (session_id, user["user_id"], clock.iso(now)),
            )
        except sqlite3.IntegrityError as exc:
            if "SELF_REPORT" in str(exc):
                raise ApiError(403, "SELF_REPORT", "不能檢舉自己的座位")
            raise ApiError(409, "DUPLICATE_REPORT", "你已經檢舉過這筆座位紀錄")
        report_id = cur.lastrowid
        count = active_report_count(conn, session_id)
        log_action(conn, "report_filed", user_id=user["user_id"], actor_id=user["user_id"], session_id=session_id,
                   seat_id=s["seat_id"], detail=f"檢舉{seat_label(s)}（目前 {count} 人檢舉）", at=now)
        flagged = False
        deadline = None
        if count >= config.REPORT_THRESHOLD:
            flagged = True
            deadline = now + timedelta(minutes=config.RETURN_DEADLINE_MINUTES)
            conn.execute(
                "UPDATE seat_session SET status = 'flagged', flagged_at = ?, deadline = ? WHERE session_id = ?",
                (clock.iso(now), clock.iso(deadline), session_id),
            )
            conn.execute(
                "UPDATE report SET status = 'escalated', threshold_reached = 1 "
                "WHERE session_id = ? AND status = 'pending'", (session_id,),
            )
            log_action(conn, "flagged", user_id=s["user_id"], session_id=session_id, seat_id=s["seat_id"],
                       detail=f"已有 {count} 位同學檢舉，需於 {config.RETURN_DEADLINE_MINUTES} 分鐘內回座", at=now)
            notify(conn, s["user_id"], "flagged", "座位已被檢舉，請儘速回座",
                   f"你的座位（{seat_label(s)}）已經收到 {count} 位同學檢舉，請於 "
                   f"{config.RETURN_DEADLINE_MINUTES} 分鐘內返回座位，否則系統將自動釋出座位。", at=now)
    return {
        "report_id": report_id,
        "session_id": session_id,
        "report_count": count,
        "report_threshold": config.REPORT_THRESHOLD,
        "flagged": flagged,
        "deadline": clock.iso(deadline) if deadline else None,
    }


# ---------------------------------------------------------------------------
# 館員功能
# ---------------------------------------------------------------------------

def admin_release(conn, admin, seat_id, *, reason=None, record_violation=False) -> dict:
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        seat = conn.execute("SELECT seat_id FROM seat WHERE seat_id = ?", (seat_id,)).fetchone()
        if not seat:
            raise ApiError(404, "SEAT_NOT_FOUND", "找不到此座位")
        s = get_active_session_for_seat(conn, seat_id)
        if not s:
            raise ApiError(404, "SESSION_NOT_FOUND", "此座位目前沒有有效的使用紀錄")
        reason_text = (reason or "").strip() or "館員手動釋出"
        _end_session(conn, s, "admin_release", actor_id=admin["user_id"], now=now,
                     detail=reason_text + ("（記違規一次）" if record_violation else ""))
        if record_violation:
            conn.execute(
                "INSERT INTO violation(session_id, user_id, created_at, reason) VALUES (?, ?, ?, ?)",
                (s["session_id"], s["user_id"], clock.iso(now), f"館員釋出並記違規：{reason_text}"),
            )
        notify(conn, s["user_id"], "admin_release", "座位已被館員釋出",
               f"你在{seat_label(s)}的座位已由館員釋出。原因：{reason_text}"
               + ("（已記違規一次）" if record_violation else ""), at=now)
    return {"seat_id": seat_id, "session_id": s["session_id"], "released": True,
            "violation_recorded": bool(record_violation)}


def admin_review(conn, admin, report_id, action, note=None) -> dict:
    if action not in ("confirm", "revoke"):
        raise ApiError(422, "INVALID_ACTION", "action 必須是 confirm 或 revoke")
    now = clock.now()
    note = (note or "").strip() or None
    with transaction(conn):
        sweep(conn, now)
        r = conn.execute("SELECT * FROM report WHERE report_id = ?", (report_id,)).fetchone()
        if not r:
            raise ApiError(404, "REPORT_NOT_FOUND", "找不到此檢舉")
        if r["status"] == "revoked":
            raise ApiError(409, "ALREADY_REVOKED", "此檢舉已經撤銷")
        s = get_session(conn, r["session_id"])
        outcome = {"report_id": report_id, "action": action, "session_status": s["status"],
                   "violation_revoked": False, "unflagged": False}

        if action == "confirm":
            conn.execute(
                "UPDATE report SET reviewed_by = ?, reviewed_at = ?, review_action = 'confirm', review_note = ? "
                "WHERE report_id = ?", (admin["user_id"], clock.iso(now), note, report_id))
            log_action(conn, "admin_confirm_report", user_id=s["user_id"], actor_id=admin["user_id"],
                       session_id=s["session_id"], seat_id=s["seat_id"],
                       detail=f"確認檢舉 #{report_id}" + (f"：{note}" if note else ""), at=now)
            return outcome

        # ---- 撤銷誤檢舉：保留紀錄，狀態改為 revoked ----
        conn.execute(
            "UPDATE report SET status = 'revoked', reviewed_by = ?, reviewed_at = ?, review_action = 'revoke', "
            "review_note = ? WHERE report_id = ?", (admin["user_id"], clock.iso(now), note, report_id))
        detail = f"撤銷檢舉 #{report_id}" + (f"：{note}" if note else "")

        if s["status"] == "flagged" and active_report_count(conn, s["session_id"]) < config.REPORT_THRESHOLD:
            # 已進入待回座：恢復為暫離中，取消回座倒數，不記違規
            conn.execute("UPDATE seat_session SET status = 'away', flagged_at = NULL, deadline = NULL "
                         "WHERE session_id = ?", (s["session_id"],))
            conn.execute("UPDATE report SET status = 'pending' WHERE session_id = ? AND status = 'escalated'",
                         (s["session_id"],))
            outcome.update(unflagged=True, session_status="away")
            detail += "；座位由待回座恢復為暫離中"
            notify(conn, s["user_id"], "report_revoked", "誤檢舉已撤銷",
                   f"館員已撤銷你在{seat_label(s)}的誤檢舉，待回座倒數已取消，不會記違規。", at=now)
        elif s["status"] == "ended" and s["end_reason"] == "auto_release":
            remaining = conn.execute(
                "SELECT COUNT(*) FROM report WHERE session_id = ? AND status = 'upheld'", (s["session_id"],)
            ).fetchone()[0]
            v = conn.execute("SELECT * FROM violation WHERE session_id = ? AND revoked_at IS NULL",
                             (s["session_id"],)).fetchone()
            if v and remaining < config.REPORT_THRESHOLD:
                # 座位已釋出無法復原（可能已有他人使用），但撤銷此次違規
                conn.execute("UPDATE violation SET revoked_at = ?, revoked_by = ? WHERE violation_id = ?",
                             (clock.iso(now), admin["user_id"], v["violation_id"]))
                outcome["violation_revoked"] = True
                detail += "；已撤銷因此產生的違規紀錄"
                notify(conn, s["user_id"], "violation_revoked", "違規紀錄已撤銷",
                       f"館員撤銷了{seat_label(s)}的誤檢舉，該次違規紀錄已撤銷。", at=now)
        log_action(conn, "admin_revoke_report", user_id=s["user_id"], actor_id=admin["user_id"],
                   session_id=s["session_id"], seat_id=s["seat_id"], detail=detail, at=now)
    return outcome
