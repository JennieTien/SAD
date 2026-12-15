"""Seed Script：建立五館示範座位、測試帳號、目前座位狀態與過去 7 天的歷史資料。

執行：  python -m app.seed          （資料庫為空時建立）
        python -m app.seed --reset  （清空後重建）

注意：
- 座位數量、編號與區域來自各館平面圖；座位狀態分布來自企畫書示範數據，不代表館內即時狀況。
- 中正圖書館（2F、3F、4F）、達賢圖書館（2F、3F、4F、5F、7F）、綜院圖書館（B1、1F、2F）、法學院圖書館（2F）與商學院圖書館的座位來自實際平面圖
  （frontend/floorplans/<code>.json，由 tools/extract_floorplan.py 從平面圖擷取），座位數、編號、區域與平面圖一致。
- 使用固定亂數種子，每次重建結果一致，方便團隊對照測試。
"""
import argparse
import json
import math
import random
import secrets
from datetime import datetime, timedelta, timezone

from . import clock, config, db
from .security import hash_password

DEMO_PASSWORD = "nccu1234"   # 只會以 PBKDF2 雜湊後存入資料庫

DEMO_ACCOUNTS = [
    {"student_no": "113000001", "name": "測試學生 A", "role": "student"},
    {"student_no": "113000002", "name": "測試學生 B", "role": "student"},
    {"student_no": "113000003", "name": "測試學生 C", "role": "student"},
    {"student_no": "113000004", "name": "測試學生 D", "role": "student"},
]

# 歷史檢舉的處理人（reviewed_by / processing_by）。只是系統紀錄：沒有密碼、不在測試帳號清單，無法登入。
# 處理檢舉請使用圖書館管理員端（/staff/）。
SYSTEM_ADMIN = {"student_no": "admin001", "name": "圖書館館員"}

# 有實際平面圖的館別：座位由 frontend/floorplans/<code>.json 建立
FLOORPLAN_LIBRARIES = {"zhongzheng", "daxian", "commerce", "law", "social"}
FLOORPLAN_ROW_GAP = 10   # 與 tools/extract_floorplan.py 相同：y 相差 10px 以內視為同一列


def load_floorplan(code: str) -> list[dict]:
    """讀取平面圖座位，回傳 [{seat_no, zone, row, col, floor}]（單一樓層、沒有標樓層的館 floor 為 None）；row 在整館內連續（seat 表有 (library, row, col) 唯一限制）。"""
    path = config.FRONTEND_DIR / "floorplans" / f"{code}.json"
    plan = json.loads(path.read_text(encoding="utf-8"))
    out, row = [], 0
    for zone in plan["zones"]:
        group = sorted((s for s in plan["seats"] if s["zone"] == zone), key=lambda s: s["y"])
        rows, last_y = [], None
        for s in group:
            if last_y is None or s["y"] - last_y > FLOORPLAN_ROW_GAP:
                rows.append([])
            rows[-1].append(s)
            last_y = s["y"]
        for r in rows:
            row += 1
            for col, s in enumerate(sorted(r, key=lambda s: s["x"]), 1):
                out.append({"seat_no": s["no"], "zone": zone, "row": row, "col": col, "floor": s.get("floor")})
    return out


def _floorplan_library(code, name, avail_ratio, away_ratio, reported):
    seats = load_floorplan(code)
    total = len(seats)
    cols = max(s["col"] for s in seats)
    return (code, name, total, cols, round(total * avail_ratio), round(total * away_ratio), reported)


# (code, 名稱, 座位總數, 座位圖欄數, 空位, 暫離, 已檢舉待館員處理)
# 空位 / 暫離為企畫書示範數據；「已檢舉」也是暫離（已超時且有 1 筆待處理檢舉），
# 與使用中由本 seed 合理分配，總和等於座位總數。
# 五館的座位數都來自平面圖，空位與暫離沿用企畫書的比例（中正 12/48、9/48；達賢 7/36、6/36；商學院 5/30、4/30；法學院 6/24、3/24；綜院 8/24、2/24）。
LIBRARIES = [
    _floorplan_library("zhongzheng", "中正圖書館", 12 / 48, 9 / 48, 3),
    _floorplan_library("daxian", "達賢圖書館", 7 / 36, 6 / 36, 2),
    _floorplan_library("commerce", "商學院圖書館", 5 / 30, 4 / 30, 2),
    _floorplan_library("law", "法學院圖書館", 6 / 24, 3 / 24, 1),
    _floorplan_library("social", "綜院圖書館", 8 / 24, 2 / 24, 1),
]

# 這些座位一定保持空位，方便直接執行驗收測試 T1（中正 5 號 → 達賢 3 號）
RESERVED_AVAILABLE = {"zhongzheng": {"5"}, "daxian": {"3"}}

SEED_STUDENT_COUNT = 2500  # 需大於所有館「使用中＋暫離（含已檢舉）」座位總數
HISTORY_DAYS = 7
RANDOM_SEED = 20261202

TABLES_IN_DELETE_ORDER = [
    "chat_message", "group_chat", "room_booking", "group_member", "group_invitation", "discussion_room",
    "notification", "activity_log", "violation", "report", "seat_session",
    "auth_token", "seat", "users", "library",
]


def _iso(dt):
    return clock.iso(dt)


def seed(reset: bool = False, path: str | None = None, now: datetime | None = None) -> dict:
    db.init_db(path)
    conn = db.connect(path)
    rng = random.Random(RANDOM_SEED)
    now = now or clock.now()
    try:
        if not reset and not db.is_empty(conn):
            return {"skipped": True}
        with db.transaction(conn):
            for t in TABLES_IN_DELETE_ORDER:
                conn.execute(f"DELETE FROM {t}")
            stats = _populate(conn, rng, now)
            stats["discussion"] = _populate_discussion(conn, now)
        return stats
    finally:
        conn.close()


def _populate(conn, rng: random.Random, now: datetime) -> dict:
    created = _iso(now - timedelta(days=120))

    # ---- 使用者 ----
    demo_hash = hash_password(DEMO_PASSWORD)
    for acc in DEMO_ACCOUNTS:
        conn.execute(
            "INSERT INTO users(student_no, name, role, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (acc["student_no"], acc["name"], acc["role"], demo_hash, created))
    conn.execute(
        "INSERT INTO users(student_no, name, role, password_hash, created_at) VALUES (?, ?, 'admin', NULL, ?)",
        (SYSTEM_ADMIN["student_no"], SYSTEM_ADMIN["name"], created))
    seed_users = []
    for i in range(1, SEED_STUDENT_COUNT + 1):
        cur = conn.execute(
            "INSERT INTO users(student_no, name, role, password_hash, created_at) VALUES (?, ?, 'student', NULL, ?)",
            (f"1109{i:05d}", f"示範學生 {i:03d}", created))
        seed_users.append(cur.lastrowid)
    free_users = seed_users[:]
    rng.shuffle(free_users)

    # ---- 圖書館與座位 ----
    lib_seats = {}
    for order, (code, name, total, cols, *_rest) in enumerate(LIBRARIES):
        cur = conn.execute(
            "INSERT INTO library(code, name, total_seats, layout_cols, sort_order) VALUES (?, ?, ?, ?, ?)",
            (code, name, total, cols, order))
        lib_id = cur.lastrowid
        if code in FLOORPLAN_LIBRARIES:
            layout = [(s["seat_no"], s["zone"], s["row"], s["col"], s["floor"]) for s in load_floorplan(code)]
        else:
            rows = math.ceil(total / cols)
            layout = []
            for i in range(total):
                r, c = divmod(i, cols)
                layout.append((str(i + 1), "A 區" if r < math.ceil(rows / 2) else "B 區", r + 1, c + 1, None))
        seats = []
        for seat_no, zone, r, c, floor in layout:
            token = f"{code[:2]}{rng.getrandbits(48):012x}"
            cur = conn.execute(
                "INSERT INTO seat(library_id, seat_no, qr_token, zone, pos_row, pos_col, floor) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (lib_id, seat_no, token, zone, r, c, floor))
            seats.append((cur.lastrowid, seat_no))
        lib_seats[code] = (lib_id, seats)

    # ---- 歷史資料（先建立，已結束的 session 不受唯一索引限制）----
    admin_id = conn.execute("SELECT user_id FROM users WHERE role = 'admin' ORDER BY user_id").fetchone()[0]
    history_count = _populate_history(conn, rng, now, lib_seats, seed_users, admin_id)

    # ---- 目前的座位狀態 ----
    current = 0
    admin_ids = [r[0] for r in conn.execute("SELECT user_id FROM users WHERE role = 'admin'")]
    for code, name, total, cols, n_avail, n_away, n_reported in LIBRARIES:
        lib_id, seats = lib_seats[code]
        reserved = RESERVED_AVAILABLE.get(code, set())
        candidates = [s for s in seats if s[1] not in reserved]
        rng.shuffle(candidates)
        n_extra_avail = n_avail - len(reserved)
        in_use = candidates[n_extra_avail:]
        away_seats = in_use[:n_away]
        reported_seats = in_use[n_away:n_away + n_reported]
        occupied_seats = in_use[n_away + n_reported:]
        assert len(occupied_seats) + n_away + n_reported + n_avail == total

        for seat_id, _ in occupied_seats:
            uid = free_users.pop()
            started = now - timedelta(minutes=rng.randint(10, 240))
            sid = _insert_session(conn, uid, seat_id, "occupied", started)
            _log(conn, "sit", uid, sid, seat_id, started)
            current += 1

        for idx, (seat_id, _) in enumerate(away_seats):
            uid = free_users.pop()
            overdue = idx % 2 == 0          # 約一半已超過暫離上限，可直接測試檢舉
            away_min = config.AWAY_LIMIT_MINUTES + rng.randint(3, 40) if overdue else rng.randint(2, 25)
            away_since = now - timedelta(minutes=away_min)
            started = away_since - timedelta(minutes=rng.randint(20, 180))
            sid = _insert_session(conn, uid, seat_id, "away", started, away_since=away_since)
            _log(conn, "sit", uid, sid, seat_id, started)
            _log(conn, "away", uid, sid, seat_id, away_since)
            current += 1

        # 已超時並被 1 位同學檢舉、等待館員到場收走物品的座位
        for seat_id, seat_no in reported_seats:
            uid = free_users.pop()
            reported_at = now - timedelta(minutes=rng.randint(2, 12))
            away_since = reported_at - timedelta(minutes=config.AWAY_LIMIT_MINUTES + rng.randint(1, 20))
            started = away_since - timedelta(minutes=rng.randint(20, 180))
            sid = _insert_session(conn, uid, seat_id, "away", started, away_since=away_since, overdue_notified=1)
            _log(conn, "sit", uid, sid, seat_id, started)
            _log(conn, "away", uid, sid, seat_id, away_since)
            _log(conn, "away_overdue", uid, sid, seat_id, away_since + timedelta(minutes=config.AWAY_LIMIT_MINUTES))
            reporter = rng.choice([u for u in seed_users if u != uid])
            _insert_report(conn, sid, reporter, reported_at, "pending")
            _log(conn, "reported", uid, sid, seat_id, reported_at, actor=None,
                 detail="暫離超時被同學檢舉，等待館員處理")
            label = f"{name} {seat_no} 號座位"
            conn.execute(
                "INSERT INTO notification(user_id, type, title, body, created_at) VALUES (?, 'reported', ?, ?, ?)",
                (uid, "你的座位已被檢舉",
                 f"你在{label}的暫離已超過 {config.AWAY_LIMIT_MINUTES} 分鐘並被同學檢舉，館員將前往處理。"
                 f"請儘快返回座位，館員確認後座位會被釋出並記違規一次。", _iso(reported_at)))
            for admin_id in admin_ids:
                conn.execute(
                    "INSERT INTO notification(user_id, type, title, body, created_at, link) "
                    "VALUES (?, 'report_filed', ?, ?, ?, '#/admin/reports')",
                    (admin_id, "有新的座位檢舉待處理",
                     f"{label}暫離已超過 {config.AWAY_LIMIT_MINUTES} 分鐘並被同學檢舉，"
                     f"請前往收走物品後在後台按「確認檢舉」釋出座位。", _iso(reported_at)))
            current += 1

    return {"libraries": len(LIBRARIES), "users": SEED_STUDENT_COUNT + len(DEMO_ACCOUNTS) + 1,
            "active_sessions": current, "history_sessions": history_count}


def _populate_history(conn, rng, now, lib_seats, seed_users, admin_id) -> int:
    count = 0
    tz = timezone(timedelta(hours=config.LOCAL_TZ_OFFSET_HOURS))
    local_today = now.astimezone(tz).date()
    for day_offset in range(HISTORY_DAYS, -1, -1):
        day = local_today - timedelta(days=day_offset)
        day_start = datetime(day.year, day.month, day.day, 8, 0, tzinfo=tz)
        weekend = day.weekday() >= 5
        for code, _name, total, *_ in LIBRARIES:
            _lib_id, seats = lib_seats[code]
            n = int(total * rng.uniform(0.9, 1.4) * (0.6 if weekend else 1.0))
            if day_offset == 0:
                n = n // 2
            for _ in range(n):
                start = day_start + timedelta(minutes=rng.randint(0, 14 * 60))
                duration = timedelta(minutes=rng.randint(30, 240))
                end = start + duration
                if end >= now - timedelta(minutes=5):
                    continue
                seat_id = rng.choice(seats)[0]
                uid = rng.choice(seed_users)
                roll = rng.random()
                reason = "leave"
                reported_release = roll < 0.05     # 暫離超時被檢舉，館員收走物品後釋出
                if reported_release:
                    reason = "admin_release"
                elif roll < 0.08:
                    reason = "switch"
                elif roll < 0.10:
                    reason = "admin_release"
                away_since = reported_at = None
                if reported_release:
                    reported_at = end - timedelta(minutes=rng.randint(5, 20))
                    away_since = reported_at - timedelta(minutes=config.AWAY_LIMIT_MINUTES + rng.randint(1, 15))
                cur = conn.execute(
                    "INSERT INTO seat_session(user_id, seat_id, status, started_at, away_since, overdue_notified, "
                    "ended_at, end_reason) VALUES (?, ?, 'ended', ?, ?, ?, ?, ?)",
                    (uid, seat_id, _iso(start), _iso(away_since) if away_since else None,
                     1 if away_since else 0, _iso(end), reason))
                sid = cur.lastrowid
                count += 1
                if reported_release:
                    _log(conn, "away_overdue", uid, sid, seat_id, away_since + timedelta(minutes=config.AWAY_LIMIT_MINUTES))
                    r = rng.choice([u for u in seed_users if u != uid])
                    started_handling = reported_at + (end - reported_at) / 2   # 不使用亂數，避免改變其他示範資料
                    conn.execute(
                        "INSERT INTO report(session_id, reporter_id, created_at, status, reviewed_by, reviewed_at, "
                        "review_action, processing_started_at, processing_by, released_at) "
                        "VALUES (?, ?, ?, 'upheld', ?, ?, 'confirm', ?, ?, ?)",
                        (sid, r, _iso(reported_at), admin_id, _iso(end), _iso(started_handling), admin_id, _iso(end)))
                    conn.execute(
                        "INSERT INTO violation(session_id, user_id, created_at, reason) VALUES (?, ?, ?, ?)",
                        (sid, uid, _iso(end),
                         f"暫離超過 {config.AWAY_LIMIT_MINUTES} 分鐘經同學檢舉，館員確認後釋出座位"))
                elif rng.random() < 0.08:
                    # 暫離超時但有人檢舉後及時回座 / 或被館員撤銷
                    t = start + timedelta(minutes=10)
                    _log(conn, "away_overdue", uid, sid, seat_id, t)
                    r = rng.choice([u for u in seed_users if u != uid])
                    _insert_report(conn, sid, r, t + timedelta(minutes=2),
                                   "revoked" if rng.random() < 0.3 else "cleared")
    return count


def _insert_session(conn, uid, seat_id, status, started, *, away_since=None, overdue_notified=0):
    cur = conn.execute(
        "INSERT INTO seat_session(user_id, seat_id, status, started_at, away_since, overdue_notified) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (uid, seat_id, status, _iso(started), _iso(away_since) if away_since else None, overdue_notified))
    return cur.lastrowid


def _insert_report(conn, sid, reporter, at, status):
    conn.execute(
        "INSERT INTO report(session_id, reporter_id, created_at, status) VALUES (?, ?, ?, ?)",
        (sid, reporter, _iso(at), status))


def _log(conn, action, uid, sid, seat_id, at, actor="self", detail=None):
    conn.execute(
        "INSERT INTO activity_log(user_id, actor_id, session_id, seat_id, action, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (uid, uid if actor == "self" else actor, sid, seat_id, action, detail, _iso(at)))


# ---------------------------------------------------------------------------
# 討論室揪團示範資料
# 討論室編號、容量與既有預約皆為「測試資料」，不代表各館實際討論室與即時預約狀況。
# 使用獨立的亂數種子，不影響上方座位資料的產生結果。
# ---------------------------------------------------------------------------

DISCUSSION_RANDOM_SEED = 20261203
MOCK_BOOKING_DAYS = 7          # 今天起 7 天內產生模擬的既有預約（第 8 天以後完全空閒，方便測試）
MOCK_NOTE = "測試資料：模擬學校討論室系統中的既有預約"

# 討論室與使用人數依「國立政治大學圖書館討論空間借用要點」（111.10.21 第 489 次主管會報修訂）第二點。
# 法學院圖書館不在要點範圍內，因此沒有討論室。可預約時段與既有預約仍為測試資料。
# (library code, 編號, 名稱, 最低報到人數, 人數上限)
DISCUSSION_ROOMS = [
    ("zhongzheng", "ZZ-A", "集思小間 A", 5, 10),
    ("zhongzheng", "ZZ-B", "集思小間 B", 3, 6),
    ("zhongzheng", "ZZ-C", "集思小間 C", 3, 6),
    ("zhongzheng", "ZZ-D", "集思小間 D", 3, 6),
    ("commerce", "CM-1", "研討室（一）", 3, 8),
    ("commerce", "CM-2", "研討室（二）", 3, 12),
    ("social", "SS-1", "研討室", 3, 12),
    ("daxian", "DX-401", "401 討論室", 3, 6),
    ("daxian", "DX-402", "402 討論室", 3, 6),
    ("daxian", "DX-403", "403 討論室", 3, 6),
    ("daxian", "DX-404", "404 討論室", 3, 9),
    ("daxian", "DX-501", "501 討論室", 1, 4),
    ("daxian", "DX-502", "502 討論室", 3, 6),
    ("daxian", "DX-503", "503 討論室", 3, 6),
    ("daxian", "DX-504", "504 討論室", 3, 6),
    ("daxian", "DX-505", "505 討論室", 3, 6),
    ("daxian", "DX-506", "506 討論室", 3, 6),
    ("daxian", "DX-507", "507 討論室", 3, 6),
    ("daxian", "DX-508", "508 討論室", 3, 6),
    ("daxian", "DX-509", "509 討論室", 3, 6),
    ("daxian", "DX-510", "510 討論室", 5, 15),
    ("daxian", "DX-511", "511 討論室", 5, 15),
    ("daxian", "DX-701", "701 討論室", 1, 4),
    ("daxian", "DX-702", "702 討論室", 3, 6),
    ("daxian", "DX-703", "703 討論室", 3, 6),
    ("daxian", "DX-704", "704 討論室", 3, 6),
    ("daxian", "DX-705", "705 討論室", 3, 6),
    ("daxian", "DX-814", "814 討論室", 5, 24),
]


def _populate_discussion(conn, now: datetime) -> dict:
    from . import group_services as gs   # 延遲匯入，避免循環相依

    rng = random.Random(DISCUSSION_RANDOM_SEED)
    tz = gs.TZ
    today = now.astimezone(tz).date()

    def uid(student_no):
        row = conn.execute("SELECT user_id FROM users WHERE student_no = ?", (student_no,)).fetchone()
        return row[0] if row else None

    def local(day_offset, hm):
        d = today + timedelta(days=day_offset)
        return gs.to_utc(d.isoformat(), hm)

    rooms = {}
    for code, room_no, name, min_people, cap in DISCUSSION_ROOMS:
        lib_id = conn.execute("SELECT library_id FROM library WHERE code = ?", (code,)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO discussion_room(library_id, room_no, room_name, capacity, min_people) VALUES (?, ?, ?, ?, ?)",
            (lib_id, room_no, name, cap, min_people))
        rooms[room_no] = (cur.lastrowid, lib_id)

    def add_group(organizer, room_no, day, start, end, min_m, max_m, name, desc, deadline, created, members):
        room_id, lib_id = rooms[room_no]
        date_str = (today + timedelta(days=day)).isoformat()
        cur = conn.execute(
            "INSERT INTO group_invitation(organizer_id, group_name, library_id, room_id, activity_date, start_time, "
            "end_time, starts_at, ends_at, min_members, max_members, description, recruitment_deadline, status, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'recruiting', ?)",
            (organizer, name, lib_id, room_id, date_str, start, end, _iso(local(day, start)), _iso(local(day, end)),
             min_m, max_m, desc, _iso(deadline), _iso(created)))
        gid = cur.lastrowid
        for i, m in enumerate([organizer] + members):
            conn.execute("INSERT INTO group_member(group_id, user_id, joined_at, member_role) VALUES (?, ?, ?, ?)",
                         (gid, m, _iso(created + timedelta(hours=i * 3)), "organizer" if i == 0 else "member"))
        return gid, room_id, date_str

    s1, s2, s3, s4 = (uid(f"1109{i:05d}") for i in (1, 2, 3, 4))
    a, b, c = uid("113000001"), uid("113000002"), uid("113000003")
    others = [r[0] for r in conn.execute("SELECT user_id FROM users WHERE student_no LIKE '1109%'").fetchall()]
    if None in (s1, s2, s3, s4, a, b, c):
        return {"rooms": len(DISCUSSION_ROOMS), "groups": 0, "mock_bookings": 0}   # 沒有示範帳號：只建立討論室

    # 1) 招募中：1 / 3 人
    add_group(s1, "DX-502", 2, "14:00", "17:00", 3, 6, "115-2 統計學期末考讀書團",
              "一起準備統計學期末考，互相討論題目。", local(1, "22:00"), now - timedelta(hours=5), [])
    # 2) 招募中：2 / 3 人，再 1 人加入就會自動成團（課堂展示用）
    add_group(s2, "ZZ-B", 1, "19:00", "21:00", 3, 5, "會計學期末小組報告討論",
              "分工整理期末報告投影片，歡迎同組或修同一門課的同學。", local(1, "18:00"), now - timedelta(hours=8), [s3])
    # 3) 已成團且活動已結束（含聊天紀錄）：測試學生 A 發起，B、C 參加
    created = now - timedelta(days=6)
    gid, room_id, date_str = add_group(a, "CM-1", -3, "10:00", "12:00", 3, 4, "微積分期中考衝刺",
                                       "期中考前最後衝刺，一起寫考古題。", local(-4, "22:00"), created, [b, c])
    formed_at = created + timedelta(hours=6)
    conn.execute("UPDATE group_invitation SET status = 'formed', formed_at = ?, activity_reminded = 1 WHERE group_id = ?",
                 (_iso(formed_at), gid))
    chat = conn.execute("INSERT INTO group_chat(group_id, created_at) VALUES (?, ?)", (gid, _iso(formed_at))).lastrowid
    conn.execute(
        "INSERT INTO room_booking(room_id, organizer_id, group_id, booking_date, start_time, end_time, booking_status, "
        "source, status_note, created_at, updated_at) VALUES (?, ?, ?, ?, '10:00', '12:00', 'confirmed', 'group', ?, ?, ?)",
        (room_id, a, gid, date_str, "示範資料：模擬館員已確認預約", _iso(formed_at), _iso(formed_at + timedelta(hours=3))))
    for i, (sender, text) in enumerate([
        (a, "大家好！成團了，我們週六 10 點在商圖研討室（一）見。"),
        (b, "好的～我會帶去年的考古題。"),
        (c, "我負責整理積分技巧的筆記。"),
        (a, "場地館員已經確認了，到時候見！"),
        (b, "今天辛苦了，謝謝大家 🙌"),
    ]):
        conn.execute("INSERT INTO chat_message(chat_id, sender_id, content, sent_at) VALUES (?, ?, ?, ?)",
                     (chat, sender, text, _iso(formed_at + timedelta(hours=2 + i * 10))))
    # 4) 未成團（已截止）：測試學生 B 曾參加
    gid, _, _ = add_group(s4, "SS-1", -2, "15:00", "17:00", 4, 6, "英文簡報練習",
                          "互相練習英文簡報並給回饋。", local(-3, "12:00"), now - timedelta(days=5), [b])
    conn.execute("UPDATE group_invitation SET status = 'failed', closed_at = recruitment_deadline WHERE group_id = ?",
                 (gid,))

    # 模擬學校系統中他人的既有預約（測試資料）
    bookings = 0
    for day in range(MOCK_BOOKING_DAYS):
        date_str = (today + timedelta(days=day)).isoformat()
        for room_no, (room_id, _lib) in rooms.items():
            for _ in range(rng.randint(0, 3)):
                start_h = rng.randint(8, 19)
                dur = rng.choice((1, 2, 2, 3))
                start, end = f"{start_h:02d}:00", f"{min(start_h + dur, 22):02d}:00"
                if not gs.room_is_free(conn, room_id, date_str, start, end):
                    continue
                conn.execute(
                    "INSERT INTO room_booking(room_id, organizer_id, booking_date, start_time, end_time, booking_status, "
                    "source, status_note, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'confirmed', 'mock_external', ?, ?, ?)",
                    (room_id, rng.choice(others), date_str, start, end, MOCK_NOTE, _iso(now), _iso(now)))
                bookings += 1
    return {"rooms": len(DISCUSSION_ROOMS), "groups": 4, "mock_bookings": bookings}


def seed_discussion_if_empty(path: str | None = None, now: datetime | None = None) -> dict | None:
    """既有資料庫升級用：座位資料已存在、但還沒有討論室資料時，只補建討論室示範資料。"""
    db.init_db(path)
    conn = db.connect(path)
    try:
        if db.is_empty(conn) or conn.execute("SELECT COUNT(*) FROM discussion_room").fetchone()[0]:
            return None
        with db.transaction(conn):
            return _populate_discussion(conn, now or clock.now())
    finally:
        conn.close()


def regenerate_qr_tokens(path: str | None = None) -> int:
    """正式上線前執行：以 secrets 重新產生所有座位的 QR token。

    seed 為了方便測試使用固定亂數種子，token 可被預測；重新產生後舊的 QR Code 全部失效，
    需要重新列印。整批在同一個交易內完成。
    """
    db.init_db(path)
    conn = db.connect(path)
    try:
        with db.transaction(conn):
            ids = [r[0] for r in conn.execute("SELECT seat_id FROM seat").fetchall()]
            # 先換成暫時值，避免新 token 與尚未更新的舊 token 撞到 UNIQUE（機率極低，但保證正確）
            for seat_id in ids:
                conn.execute("UPDATE seat SET qr_token = ? WHERE seat_id = ?", (f"tmp-{seat_id}", seat_id))
            for seat_id in ids:
                conn.execute("UPDATE seat SET qr_token = ? WHERE seat_id = ?", (secrets.token_urlsafe(16), seat_id))
        return len(ids)
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="建立示範資料")
    parser.add_argument("--reset", action="store_true", help="清空現有資料後重建")
    parser.add_argument("--regen-qr", action="store_true",
                        help="以 secrets 重新產生所有座位的 QR token（正式上線前執行；舊 QR Code 會失效）")
    args = parser.parse_args()
    if args.regen_qr:
        n = regenerate_qr_tokens()
        print(f"已重新產生 {n} 個座位的 QR token，舊的 QR Code 已全部失效，請重新列印。")
        return
    result = seed(reset=args.reset)
    if result.get("skipped"):
        print("資料庫已有資料，略過。若要重建請加上 --reset")
    else:
        print(f"Seed 完成：{result}")
        print("測試帳號（密碼皆為 %s）：" % DEMO_PASSWORD)
        for a in DEMO_ACCOUNTS:
            print(f"  {a['student_no']:<10} {a['name']}（{a['role']}）")


if __name__ == "__main__":
    main()
