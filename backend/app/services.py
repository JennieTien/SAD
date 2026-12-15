"""核心商業邏輯。

所有會改變狀態的函式都在 db.transaction()（BEGIN IMMEDIATE）內執行，
並且在動作前先呼叫 sweep()，確保暫離超時的座位一定先被標記。

座位狀態：occupied（使用中）→ away（暫離中，未滿 AWAY_LIMIT_MINUTES）
→ away 且已超時（可檢舉）。同學檢舉後通知館員，館員到場收走物品、
按下「確認檢舉」才釋出座位並記違規一次；使用者在館員確認前回座則檢舉解除。
"""
import json
import sqlite3
import threading
from datetime import timedelta

from . import clock, config, db
from .db import transaction
from .errors import ApiError

ACTIVE_STATUSES = ("occupied", "away")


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


def notify(conn, user_id, ntype, title, body, at=None, link=None):
    conn.execute(
        "INSERT INTO notification(user_id, type, title, body, created_at, link) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, ntype, title, body, clock.iso(at or clock.now()), link),
    )


def notify_admins(conn, ntype, title, body, at=None, link=None):
    for (admin_id,) in conn.execute("SELECT user_id FROM users WHERE role = 'admin'").fetchall():
        notify(conn, admin_id, ntype, title, body, at=at, link=link)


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
        "SELECT COUNT(DISTINCT reporter_id) FROM report WHERE session_id = ? AND status = 'pending'",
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
        "UPDATE report SET status = ? WHERE session_id = ? AND status = 'pending'",
        (report_status, session["session_id"]),
    )
    log_action(conn, reason, user_id=session["user_id"], actor_id=actor_id,
               session_id=session["session_id"], seat_id=session["seat_id"], detail=detail, at=now)


# ---------------------------------------------------------------------------
# 排程：暫離超時 → 可檢舉（只通知一次）
# ---------------------------------------------------------------------------

def _away_limit_iso(now):
    """away_since 早於此時間（嚴格小於）＝ 暫離「超過」AWAY_LIMIT_MINUTES。"""
    return clock.iso(now - timedelta(minutes=config.AWAY_LIMIT_MINUTES))


def needs_sweep(conn, now=None) -> bool:
    row = conn.execute(
        "SELECT 1 FROM seat_session WHERE status = 'away' AND overdue_notified = 0 AND away_since < ? LIMIT 1",
        (_away_limit_iso(now or clock.now()),),
    ).fetchone()
    return row is not None


def sweep(conn, now=None) -> dict:
    """必須在交易內呼叫。回傳處理數量。

    座位不會被系統自動釋出：超時只會讓座位變成「可檢舉」，
    釋出一律由館員確認檢舉後執行。
    """
    now = now or clock.now()
    result = {"overdue_marked": 0}
    overdue = conn.execute(
        SESSION_SELECT + " WHERE ss.status = 'away' AND ss.overdue_notified = 0 AND ss.away_since < ?",
        (_away_limit_iso(now),),
    ).fetchall()
    for s in overdue:
        conn.execute("UPDATE seat_session SET overdue_notified = 1 WHERE session_id = ?", (s["session_id"],))
        overdue_at = clock.parse(s["away_since"]) + timedelta(minutes=config.AWAY_LIMIT_MINUTES)
        log_action(conn, "away_overdue", user_id=s["user_id"], session_id=s["session_id"],
                   seat_id=s["seat_id"], at=overdue_at)
        notify(conn, s["user_id"], "away_overdue", f"暫離已超過 {config.AWAY_LIMIT_MINUTES} 分鐘",
               f"你在{seat_label(s)}的暫離時間已超過 {config.AWAY_LIMIT_MINUTES} 分鐘，"
               f"其他同學現在可以提出檢舉，請儘快返回座位。", at=now)
        result["overdue_marked"] += 1
    return result


def run_sweep(conn, now=None) -> dict:
    """在交易外呼叫：只有真的需要處理時才取得寫入鎖。"""
    if not needs_sweep(conn, now):
        return {"overdue_marked": 0}
    with transaction(conn):
        return sweep(conn, now)


# ---------------------------------------------------------------------------
# 座位狀態序列化
# ---------------------------------------------------------------------------

def describe_session(row, *, now, viewer_id=None, viewer_role="student", i_reported=False,
                     report_count=0) -> dict:
    """將 session 資料轉為前端使用的狀態（剩餘秒數皆由後端計算）。

    status 只有 available / occupied / away；away 且 is_overdue = 「可檢舉」。
    report_count > 0 代表已有同學檢舉、正在等待館員處理。
    """
    status = row["status"] if row["status"] else "available"
    info = {
        "status": status,
        "session_id": row["session_id"],
        "started_at": row["started_at"],
        "is_mine": viewer_id is not None and row["user_id"] == viewer_id,
        "report_count": report_count,
        "i_reported": bool(i_reported),
        "away_since": None,
        "away_elapsed_seconds": None,
        "away_remaining_seconds": None,
        "is_overdue": False,
        "can_report": False,
    }
    if status == "available":
        return info
    limit = config.AWAY_LIMIT_MINUTES * 60
    if status == "away" and row["away_since"]:
        elapsed = int((now - clock.parse(row["away_since"])).total_seconds())
        info.update(
            away_since=row["away_since"],
            away_elapsed_seconds=max(0, elapsed),
            away_remaining_seconds=max(0, limit - elapsed),
            is_overdue=elapsed > limit,          # 「超過」60 分鐘：剛好 60:00 還不行，60:01 起可檢舉
        )
    info["can_report"] = (
        viewer_role == "student"
        and status == "away"
        and info["is_overdue"]
        and not info["is_mine"]
        and not info["i_reported"]
        and report_count == 0       # 已有人檢舉、等待館員處理時不需再檢舉
    )
    return info


def seats_for_library(conn, library_id, viewer, *, include_users=False, now=None) -> list[dict]:
    now = now or clock.now()
    rows = conn.execute(
        """
        SELECT s.seat_id, s.seat_no, s.zone, s.pos_row, s.pos_col, s.qr_token,
               ss.session_id, ss.user_id, ss.status, ss.started_at, ss.away_since,
               u.name AS user_name, u.student_no AS user_student_no,
               (SELECT COUNT(DISTINCT r.reporter_id) FROM report r
                 WHERE r.session_id = ss.session_id AND r.status = 'pending') AS report_count,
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
        # QR token 只提供給館員（列印 QR Code）；學生必須實際掃描座位上的 QR Code 才能入座
        if include_users:
            item["qr_token"] = r["qr_token"]
        if include_users and r["user_id"]:
            item["user"] = {"user_id": r["user_id"], "name": r["user_name"], "student_no": r["user_student_no"]}
        seats.append(item)
    return seats


def library_summaries(conn, now=None) -> list[dict]:
    now = now or clock.now()
    away_limit = clock.iso(now - timedelta(minutes=config.AWAY_LIMIT_MINUTES))
    libs = conn.execute("SELECT * FROM library ORDER BY sort_order, library_id").fetchall()
    seat_counts = dict(conn.execute(
        "SELECT library_id, COUNT(*) FROM seat WHERE is_active = 1 GROUP BY library_id").fetchall())
    status_counts = {}
    empty = {"occupied": 0, "away": 0, "overdue": 0, "reported": 0}
    for lib_id, status, overdue, reported, cnt in conn.execute(
        """
        SELECT s.library_id, ss.status, (ss.status = 'away' AND ss.away_since < ?) AS overdue,
               EXISTS (SELECT 1 FROM report r WHERE r.session_id = ss.session_id AND r.status = 'pending') AS reported,
               COUNT(*)
        FROM seat_session ss JOIN seat s ON s.seat_id = ss.seat_id
        WHERE ss.status <> 'ended' AND s.is_active = 1
        GROUP BY 1, 2, 3, 4
        """,
        (away_limit,),
    ).fetchall():
        d = status_counts.setdefault(lib_id, dict(empty))
        d[status] += cnt
        if overdue:
            d["overdue"] += cnt
        if reported:
            d["reported"] += cnt
    result = []
    for lib in libs:
        total = seat_counts.get(lib["library_id"], 0)
        c = status_counts.get(lib["library_id"], empty)
        in_use = c["occupied"] + c["away"]
        result.append({
            "library_id": lib["library_id"],
            "code": lib["code"],
            "name": lib["name"],
            "total_seats": total,
            "layout_cols": lib["layout_cols"],
            "available": total - in_use,
            "occupied": c["occupied"],
            "away": c["away"],
            "away_overdue": c["overdue"],          # 可檢舉（暫離已超時）
            "reported": c["reported"],             # 已被檢舉、等待館員處理
            "utilization": round(in_use / total, 4) if total else 0,
            # 人流量：實際在館內的人（使用中）÷ 座位數；暫離的人不在座位上，不計入
            "crowd_rate": round(c["occupied"] / total, 4) if total else 0,
        })
    return result


# ---------------------------------------------------------------------------
# 學生端座位圖：共用快取
# ---------------------------------------------------------------------------
# 中正有上千個座位，每次組座位圖約 20～30 ms 的 CPU。任何寫入都會讓所有開著畫面的人在同一瞬間重抓
# （SSE change），100 人同時請求時會在 GIL 上排隊數秒。座位圖中只有 is_mine／i_reported／can_report
# 三個欄位因人而異，其餘內容對所有人都一樣，因此：
#   1. 與觀看者無關的部分，以（資料庫、state_version、目前秒數）為鍵計算一次，所有人共用；
#      每次寫入交易都會遞增 state_version，剩餘秒數等欄位只依賴「目前秒數」，所以快取不會過期失真。
#   2. 每位觀看者只重新產生「自己的座位」與「自己檢舉過的座位」等少數幾筆。
# 結果與 seats_for_library(conn, library_id, viewer) 逐位元組相同（tests/test_seat_cache.py 驗證）。

_JSON_OPTS = dict(ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":"))
_seat_cache: dict = {}            # library_id -> (key, summary, base_seats, encoded_parts)
_seat_cache_locks: dict = {}
_seat_cache_guard = threading.Lock()


def _dumps(obj) -> bytes:
    return json.dumps(obj, **_JSON_OPTS).encode("utf-8")


def _shared_seats(conn, library_id, now):
    """與觀看者無關的座位圖（以一般學生、未檢舉過任何座位的角度計算）。呼叫端須在讀取快照內。"""
    key = (config.DB_PATH, db.state_version(conn), clock.iso(now))
    hit = _seat_cache.get(library_id)
    if hit and hit[0] == key:
        return hit
    with _seat_cache_guard:
        lock = _seat_cache_locks.setdefault(library_id, threading.Lock())
    with lock:                    # 同一館只讓一個請求計算，其他請求等它算完直接共用
        hit = _seat_cache.get(library_id)
        if hit and hit[0] == key:
            return hit
        summary = next((l for l in library_summaries(conn, now=now) if l["library_id"] == library_id), None)
        base = seats_for_library(conn, library_id, {"user_id": None, "role": "student"}, now=now) if summary else []
        entry = (key, summary, base, [_dumps(s) for s in base])
        _seat_cache[library_id] = entry
        return entry


def library_seats_json(conn, library_id, viewer, rules: dict) -> bytes | None:
    """學生端 GET /api/libraries/{id}/seats 的完整回應（JSON bytes）；找不到館別回傳 None。"""
    now = clock.now()
    conn.execute("BEGIN")         # 讀取快照：版本號、座位、個人資料來自同一個時間點
    try:
        _, summary, base, parts = _shared_seats(conn, library_id, now)
        if summary is None:
            return None
        uid = viewer["user_id"]
        mine = {r[0] for r in conn.execute(
            "SELECT session_id FROM seat_session WHERE user_id = ? AND status <> 'ended'", (uid,))}
        reported = {r[0] for r in conn.execute(
            "SELECT DISTINCT r.session_id FROM report r JOIN seat_session ss ON ss.session_id = r.session_id "
            "WHERE r.reporter_id = ? AND ss.status <> 'ended'", (uid,))}
    finally:
        conn.execute("COMMIT")
    is_student = viewer["role"] == "student"
    if mine or reported or not is_student:
        parts = list(parts)
        for i, s in enumerate(base):
            sid = s["session_id"]
            is_mine, i_rep = sid in mine, sid in reported
            if is_mine or i_rep or (s["can_report"] and not is_student):
                personal = dict(s, is_mine=is_mine, i_reported=i_rep,
                                can_report=s["can_report"] and is_student and not is_mine and not i_rep)
                parts[i] = _dumps(personal)
    return (b'{"server_time":' + _dumps(clock.iso(now)) + b',"library":' + _dumps(summary)
            + b',"seats":[' + b",".join(parts) + b'],"rules":' + _dumps(rules) + b"}")


REPORT_RESULT_HOURS = 3    # 檢舉人座位頁面顯示「檢舉已處理」的期間


def my_recent_report_results(conn, user, now=None) -> list[dict]:
    """檢舉人最近被處理（釋出座位／檢舉不成立）的檢舉，供座位頁面即時顯示「檢舉已處理」。"""
    now = now or clock.now()
    since = clock.iso(now - timedelta(hours=REPORT_RESULT_HOURS))
    rows = conn.execute(
        """
        SELECT r.report_id, r.status, r.reviewed_at, s.seat_id, s.seat_no, l.library_id, l.name AS library_name
        FROM report r
        JOIN seat_session ss ON ss.session_id = r.session_id
        JOIN seat s ON s.seat_id = ss.seat_id
        JOIN library l ON l.library_id = s.library_id
        WHERE r.reporter_id = ? AND r.status IN ('upheld', 'revoked') AND r.reviewed_at >= ?
        ORDER BY r.reviewed_at DESC, r.report_id DESC LIMIT 10
        """,
        (user["user_id"], since)).fetchall()
    return [dict(r, result="released" if r["status"] == "upheld" else "not_established") for r in rows]


def my_recent_seat_release(conn, user, now=None) -> dict | None:
    """被檢舉者：最近一次因檢舉成立被館員釋出的座位（之後尚未再入座），供首頁即時顯示「座位已釋出」。"""
    now = now or clock.now()
    since = clock.iso(now - timedelta(hours=REPORT_RESULT_HOURS))
    row = conn.execute(
        """
        SELECT ss.session_id, ss.ended_at, r.report_id, s.seat_id, s.seat_no, l.library_id, l.name AS library_name
        FROM seat_session ss
        JOIN report r ON r.session_id = ss.session_id AND r.status = 'upheld'
        JOIN seat s ON s.seat_id = ss.seat_id
        JOIN library l ON l.library_id = s.library_id
        WHERE ss.user_id = ? AND ss.status = 'ended' AND ss.end_reason = 'admin_release' AND ss.ended_at >= ?
          AND NOT EXISTS (SELECT 1 FROM seat_session s2 WHERE s2.user_id = ss.user_id AND s2.session_id > ss.session_id)
        ORDER BY ss.session_id DESC, r.report_id DESC LIMIT 1
        """,
        (user["user_id"], since)).fetchone()
    return dict(row) if row else None


def my_current_seat(conn, user) -> dict | None:
    s = get_active_session_for_user(conn, user["user_id"])
    if not s:
        return None
    info = describe_session(s, now=clock.now(), viewer_id=user["user_id"], viewer_role=user["role"],
                            report_count=active_report_count(conn, s["session_id"]))
    info.update(seat_id=s["seat_id"], seat_no=s["seat_no"], library_id=s["library_id"],
                library_name=s["library_name"])
    # 最近一次暫離的檢舉被判定不成立（撤銷）：座位頁面顯示「檢舉不成立」，直到下一次暫離為止
    # 以紀錄順序判斷（避免同一秒內的時間比較誤差）：最後一筆「暫離／撤銷檢舉」紀錄是撤銷才顯示
    last = conn.execute(
        "SELECT action FROM activity_log WHERE session_id = ? AND action IN ('away', 'admin_revoke_report') "
        "ORDER BY log_id DESC LIMIT 1", (s["session_id"],)).fetchone()
    revoked = None
    if last and last["action"] == "admin_revoke_report" and info["report_count"] == 0:
        revoked = conn.execute(
            "SELECT report_id, reviewed_at FROM report WHERE session_id = ? AND status = 'revoked' "
            "ORDER BY reviewed_at DESC, report_id DESC LIMIT 1", (s["session_id"],)).fetchone()
    info["report_revoked"] = dict(revoked) if revoked else None
    return info


# ---------------------------------------------------------------------------
# 入座（含一人一席、換座、QR）
# ---------------------------------------------------------------------------

def sit(conn, user, *, qr_token=None, confirm_switch=False) -> dict:
    """入座。必須掃描座位上的 QR Code（qr_token），不能只憑座位編號入座。
    入座的座位一律以掃描到的 QR Code 為準。"""
    _require_student(user)
    if not qr_token:
        raise ApiError(400, "QR_REQUIRED", "請掃描座位上的 QR Code 入座")
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        seat = conn.execute(
            "SELECT s.*, l.name AS library_name FROM seat s JOIN library l ON l.library_id = s.library_id "
            "WHERE s.qr_token = ? AND s.is_active = 1", (qr_token,)).fetchone()
        if not seat:
            raise ApiError(404, "SEAT_NOT_FOUND", "QR Code 無效或座位已停用")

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
                   seat_id=seat["seat_id"], detail="QR Code 入座", at=now)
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


def _raise_if_released(conn, user, session_id):
    s = get_session(conn, session_id)
    if s and s["user_id"] == user["user_id"] and s["status"] == "ended" and s["end_reason"] == "admin_release":
        raise ApiError(409, "SEAT_RELEASED", "你的座位已由館員釋出")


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
        sweep(conn, now)
        _raise_if_released(conn, user, session_id)
        s = _get_own_active_session(conn, user, session_id)
        if s["status"] != "away":
            raise ApiError(409, "INVALID_STATE", "你目前不在暫離狀態")
        away_seconds = int((now - clock.parse(s["away_since"])).total_seconds())
        conn.execute(
            "UPDATE seat_session SET status = 'occupied', away_since = NULL, overdue_notified = 0 "
            "WHERE session_id = ?",
            (session_id,),
        )
        # 館員確認前回座：本次暫離的檢舉全部解除（保留紀錄，狀態改為 cleared）
        cleared = conn.execute(
            "UPDATE report SET status = 'cleared' WHERE session_id = ? AND status = 'pending'",
            (session_id,),
        ).rowcount
        detail = f"暫離 {away_seconds // 60} 分 {away_seconds % 60} 秒"
        if cleared:
            detail += "；館員處理前已回座，檢舉已解除"
        log_action(conn, "return", user_id=user["user_id"], actor_id=user["user_id"], session_id=session_id,
                   seat_id=s["seat_id"], detail=detail, at=now)
    return {"session_id": session_id, "status": "occupied", "reports_cleared": cleared}


def leave(conn, user, session_id) -> dict:
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        _raise_if_released(conn, user, session_id)
        s = _get_own_active_session(conn, user, session_id)
        _end_session(conn, s, "leave", actor_id=user["user_id"], now=now)
    return {"session_id": session_id, "status": "ended"}


# ---------------------------------------------------------------------------
# 檢舉
# ---------------------------------------------------------------------------

def file_report(conn, user, session_id, note=None) -> dict:
    """檢舉暫離超時的座位：1 人檢舉即通知館員到場處理，座位暫不釋出。note 為選填的補充說明。"""
    _require_student(user)
    now = clock.now()
    note = (note or "").strip() or None
    if note and len(note) > 200:
        raise ApiError(422, "NOTE_TOO_LONG", "補充說明最多 200 字")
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
        if s["status"] != "away":
            raise ApiError(422, "NOT_AWAY", "此座位目前有人使用，並非暫離狀態")
        elapsed = (now - clock.parse(s["away_since"])).total_seconds()
        if elapsed <= config.AWAY_LIMIT_MINUTES * 60:
            # 距離「超過 60 分鐘」還要幾秒（剛好 60:00 時還需 1 秒）
            remain = int(config.AWAY_LIMIT_MINUTES * 60 - elapsed) + 1
            raise ApiError(422, "NOT_OVERDUE",
                           f"暫離尚未超過 {config.AWAY_LIMIT_MINUTES} 分鐘，還需 {remain // 60} 分 {remain % 60} 秒才能檢舉",
                           remaining_seconds=remain)
        if active_report_count(conn, session_id) > 0:
            raise ApiError(409, "ALREADY_REPORTED", "已有同學檢舉此座位，正在等待館員處理")
        try:
            cur = conn.execute(
                "INSERT INTO report(session_id, reporter_id, created_at, status, reporter_note) "
                "VALUES (?, ?, ?, 'pending', ?)",
                (session_id, user["user_id"], clock.iso(now), note),
            )
        except sqlite3.IntegrityError as exc:
            if "SELF_REPORT" in str(exc):
                raise ApiError(403, "SELF_REPORT", "不能檢舉自己的座位")
            raise ApiError(409, "DUPLICATE_REPORT", "你已經檢舉過這筆座位紀錄")
        report_id = cur.lastrowid
        log_action(conn, "report_filed", user_id=user["user_id"], actor_id=user["user_id"], session_id=session_id,
                   seat_id=s["seat_id"], detail=f"檢舉{seat_label(s)}，已通知館員", at=now)
        log_action(conn, "reported", user_id=s["user_id"], session_id=session_id, seat_id=s["seat_id"],
                   detail="暫離超時被同學檢舉，等待館員處理", at=now)
        notify_admins(conn, "report_filed", "有新的座位檢舉待處理",
                      f"{seat_label(s)}暫離已超過 {config.AWAY_LIMIT_MINUTES} 分鐘並被同學檢舉，"
                      f"請前往收走物品後在後台按「確認檢舉」釋出座位。", at=now, link="#/admin/reports")
        notify(conn, s["user_id"], "reported", "你的座位已被檢舉",
               f"你在{seat_label(s)}的暫離已超過 {config.AWAY_LIMIT_MINUTES} 分鐘並被同學檢舉，館員將前往處理。"
               f"請儘快返回座位，館員確認後座位會被釋出並記違規一次。", at=now)
    return {"report_id": report_id, "session_id": session_id, "status": "pending"}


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


def _confirm_and_release(conn, actor, r, s, note, now):
    """館員確認檢舉並釋出座位（必須在交易內呼叫）。

    同一個交易內：檢舉改為已釋出並記錄時間 → 結束原使用者的座位紀錄（座位變回空位，
    原使用者之後的暫離／回座／離座操作都會被拒絕）→ 記違規 → 通知。交易結束時 state_version
    遞增，學生端會即時收到更新。
    """
    if r["status"] == "upheld":
        raise ApiError(409, "ALREADY_RELEASED", "此案件已釋出座位，不可重複釋出")
    if r["status"] == "revoked":
        raise ApiError(409, "ALREADY_REVOKED", "此檢舉已撤銷（被檢舉者已回座），無法釋出座位")
    if r["status"] != "pending" or s["status"] != "away":
        raise ApiError(409, "REPORT_NOT_PENDING", "使用者已回座或離座，此檢舉已結束，無法釋出座位")
    n = clock.iso(now)
    cur = conn.execute(
        "UPDATE report SET reviewed_by = ?, reviewed_at = ?, review_action = 'confirm', review_note = ?, "
        "released_at = ?, processing_started_at = COALESCE(processing_started_at, ?), "
        "processing_by = COALESCE(processing_by, ?) "
        "WHERE report_id = ? AND status = 'pending' AND released_at IS NULL",
        (actor["user_id"], n, note, n, n, actor["user_id"], r["report_id"]))
    if cur.rowcount != 1:
        raise ApiError(409, "ALREADY_RELEASED", "此案件已釋出座位，不可重複釋出")
    detail = f"確認檢舉 #{r['report_id']}，館員已收走物品並釋出座位（違規 +1）" + (f"：{note}" if note else "")
    log_action(conn, "admin_confirm_report", user_id=s["user_id"], actor_id=actor["user_id"],
               session_id=s["session_id"], seat_id=s["seat_id"], detail=detail, at=now)
    _end_session(conn, s, "admin_release", actor_id=actor["user_id"], now=now,
                 report_status="upheld", detail=detail)
    conn.execute(
        "INSERT INTO violation(session_id, user_id, created_at, reason) VALUES (?, ?, ?, ?)",
        (s["session_id"], s["user_id"], n,
         f"暫離超過 {config.AWAY_LIMIT_MINUTES} 分鐘經同學檢舉，館員確認後釋出座位"),
    )
    notify(conn, s["user_id"], "admin_release", "座位已被館員釋出",
           f"你在{seat_label(s)}的座位因暫離超過 {config.AWAY_LIMIT_MINUTES} 分鐘被檢舉，"
           f"館員已收走物品並釋出座位，違規次數 +1。物品請洽圖書館櫃台。", at=now)
    notify(conn, r["reporter_id"], "report_upheld", "你的檢舉已處理",
           f"你檢舉的{seat_label(s)}已由館員確認並釋出，現在可以入座。", at=now)


def admin_review(conn, admin, report_id, action, note=None) -> dict:
    """confirm：館員已收走物品，釋出座位並記違規一次。revoke：撤銷誤檢舉。"""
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
                   "released": False, "violation_revoked": False}

        if action == "confirm":
            if r["status"] == "upheld":
                raise ApiError(409, "ALREADY_CONFIRMED", "此檢舉已經確認，座位已釋出")
            _confirm_and_release(conn, admin, r, s, note, now)
            outcome.update(released=True, session_status="ended")
            return outcome

        # ---- 撤銷誤檢舉：保留紀錄，狀態改為 revoked ----
        was_upheld = r["status"] == "upheld"
        conn.execute(
            "UPDATE report SET status = 'revoked', reviewed_by = ?, reviewed_at = ?, review_action = 'revoke', "
            "review_note = ? WHERE report_id = ?", (admin["user_id"], clock.iso(now), note, report_id))
        detail = f"撤銷檢舉 #{report_id}" + (f"：{note}" if note else "")
        if s["status"] == "away":
            notify(conn, s["user_id"], "report_revoked", "檢舉不成立",
                   f"館員已撤銷你在{seat_label(s)}的誤檢舉，檢舉不成立，座位會保留給你，不會被釋出，也不會記違規。", at=now)
        elif was_upheld:
            v = conn.execute("SELECT * FROM violation WHERE session_id = ? AND revoked_at IS NULL",
                             (s["session_id"],)).fetchone()
            if v:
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


# ---------------------------------------------------------------------------
# 圖書館管理員端：檢舉案件（待處理 → 處理中 → 已釋出）
# ---------------------------------------------------------------------------

CASE_STATUS = {
    "pending": "待處理",
    "processing": "處理中",
    "released": "已釋出",
    "revoked": "已處理・檢舉不成立",   # 管理員確認被檢舉者已回座（或館員後台撤銷誤檢舉）：不釋出、不記違規
    "ended": "已結束",       # 館員處理前使用者已回座／離座：不需要再處理
}
ENDED_REASON = {
    "cleared": "使用者在館員處理前已回座，檢舉自動解除",
    "closed": "使用者在館員處理前已離座，座位已空出",
}
REVOKED_REASON = "管理員已處理：被檢舉者已回座，檢舉不成立，座位保留給原使用者、維持使用中，不記違規"


def case_status(report_row) -> str:
    if report_row["status"] == "upheld":
        return "released"
    if report_row["status"] == "revoked":
        return "revoked"
    if report_row["status"] == "pending":
        return "processing" if report_row["processing_started_at"] else "pending"
    return "ended"


def staff_start_processing(conn, staff, report_id) -> dict:
    """管理員按下「開始處理」：記錄開始處理時間，案件變成「處理中」。座位狀態不變。"""
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        r = conn.execute("SELECT * FROM report WHERE report_id = ?", (report_id,)).fetchone()
        if not r:
            raise ApiError(404, "REPORT_NOT_FOUND", "找不到此檢舉案件")
        status = case_status(r)
        if status == "released":
            raise ApiError(409, "ALREADY_RELEASED", "此案件已釋出座位")
        if status == "revoked":
            raise ApiError(409, "ALREADY_REVOKED", "此檢舉已撤銷，不需要處理")
        if status == "ended":
            raise ApiError(409, "REPORT_NOT_PENDING", "使用者已回座或離座，此案件已結束，不需要處理")
        if status == "processing":
            raise ApiError(409, "ALREADY_PROCESSING", "此案件已經在處理中")
        cur = conn.execute(
            "UPDATE report SET processing_started_at = ?, processing_by = ? "
            "WHERE report_id = ? AND status = 'pending' AND processing_started_at IS NULL",
            (clock.iso(now), staff["user_id"], report_id))
        if cur.rowcount != 1:
            raise ApiError(409, "ALREADY_PROCESSING", "此案件已經在處理中")
        s = get_session(conn, r["session_id"])
        log_action(conn, "admin_start_processing", user_id=s["user_id"], actor_id=staff["user_id"],
                   session_id=s["session_id"], seat_id=s["seat_id"],
                   detail=f"開始處理檢舉 #{report_id}，前往現場確認", at=now)
    return {"report_id": report_id, "case_status": "processing", "processing_started_at": clock.iso(now)}


def staff_release(conn, staff, report_id) -> dict:
    """管理員確認已檢查並收走物品後釋出座位。與館員後台「確認檢舉」使用同一套交易邏輯。"""
    now = clock.now()
    with transaction(conn):
        sweep(conn, now)
        r = conn.execute("SELECT * FROM report WHERE report_id = ?", (report_id,)).fetchone()
        if not r:
            raise ApiError(404, "REPORT_NOT_FOUND", "找不到此檢舉案件")
        s = get_session(conn, r["session_id"])
        _confirm_and_release(conn, staff, r, s, None, now)
    return {"report_id": report_id, "case_status": "released", "released_at": clock.iso(now),
            "seat_id": s["seat_id"], "seat_status": "available"}


def staff_revoke(conn, staff, report_id) -> dict:
    """管理員到現場發現被檢舉者已回座：撤銷檢舉，座位維持原使用者使用（改回使用中），不記違規。"""
    now = clock.now()
    n = clock.iso(now)
    with transaction(conn):
        sweep(conn, now)
        r = conn.execute("SELECT * FROM report WHERE report_id = ?", (report_id,)).fetchone()
        if not r:
            raise ApiError(404, "REPORT_NOT_FOUND", "找不到此檢舉案件")
        status = case_status(r)
        if status == "released":
            raise ApiError(409, "ALREADY_RELEASED", "此案件已釋出座位，無法撤銷")
        if status == "revoked":
            raise ApiError(409, "ALREADY_REVOKED", "此檢舉已撤銷")
        if status == "ended":
            raise ApiError(409, "REPORT_NOT_PENDING", "此案件已結束，不需要處理")
        s = get_session(conn, r["session_id"])
        if s["status"] != "away":
            raise ApiError(409, "REPORT_NOT_PENDING", "使用者已不在暫離狀態，此檢舉已結束")
        # 同一次暫離的所有待處理檢舉一併撤銷（被檢舉者已回座）
        conn.execute(
            "UPDATE report SET status = 'revoked', reviewed_by = ?, reviewed_at = ?, review_action = 'revoke', "
            "processing_started_at = COALESCE(processing_started_at, ?), "
            "processing_by = COALESCE(processing_by, ?) WHERE session_id = ? AND status = 'pending'",
            (staff["user_id"], n, n, staff["user_id"], s["session_id"]))
        conn.execute(
            "UPDATE seat_session SET status = 'occupied', away_since = NULL, overdue_notified = 0 "
            "WHERE session_id = ?", (s["session_id"],))
        detail = f"撤銷檢舉 #{report_id}：管理員到現場確認被檢舉者已回座，座位改回使用中（不記違規）"
        log_action(conn, "admin_revoke_report", user_id=s["user_id"], actor_id=staff["user_id"],
                   session_id=s["session_id"], seat_id=s["seat_id"], detail=detail, at=now)
        notify(conn, s["user_id"], "report_revoked", "檢舉不成立",
               f"管理員確認你已回到{seat_label(s)}，檢舉不成立，座位會保留給你、維持使用中，不會記違規。", at=now)
        notify(conn, r["reporter_id"], "report_revoked", "你的檢舉已處理",
               f"管理員到現場確認{seat_label(s)}的使用者已回座，此次檢舉已撤銷。", at=now)
    return {"report_id": report_id, "case_status": "revoked", "seat_id": s["seat_id"], "session_status": "occupied"}
