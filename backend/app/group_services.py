"""討論室揪團商業邏輯。

沿用座位系統的做法：
- 所有寫入都在 db.transaction()（BEGIN IMMEDIATE）內，「讀取→檢查→寫入」在同一把鎖內完成；
- 動作前先執行 group_sweep()，逾期未成團的揪團一定先被處理，不會因排程延遲而讓人在截止後加入；
- 後端檢查之外，schema.sql 的唯一限制與觸發器是最後防線（重複加入、超過人數、未成團建群、重複預約）。

重要：揪團「成團」只代表讀書團成立，不代表討論室已預約成功。尚未串接學校系統時，
成團後的場地預約一律為 pending（已成團，待確認場地預約），由館員確認。
"""
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

from . import clock, config
from .db import transaction
from .errors import ApiError
from .room_gateway import get_gateway

TZ = timezone(timedelta(hours=config.LOCAL_TZ_OFFSET_HOURS))
ACTIVE_GROUP = ("recruiting", "formed")
ACTIVE_BOOKING = ("pending", "confirmed")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

NO_ROOM_MESSAGE = ("此時段沒有符合人數規定的空閒討論室（容量需容納最高人數，且最低報到人數不能多於最低成團人數），"
                   "請調整時間、人數或圖書館")

# ---------------------------------------------------------------------------
# 時間工具（日期／時段皆為台灣當地時間）
# ---------------------------------------------------------------------------

def local_today(now: datetime) -> date:
    return now.astimezone(TZ).date()


def to_utc(date_str: str, time_str: str) -> datetime:
    d = date.fromisoformat(date_str)
    h, m = (int(x) for x in time_str.split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ).astimezone(timezone.utc)


def mins(t: str) -> int:
    h, m = (int(x) for x in t.split(":"))
    return h * 60 + m


def hhmm(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def parse_date(value: str | None, now: datetime) -> date:
    if not value:
        return local_today(now)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError(422, "INVALID_DATE", "日期格式錯誤，請使用 YYYY-MM-DD")


def check_window(d: date, now: datetime) -> None:
    today = local_today(now)
    last = today + timedelta(days=config.ROOM_BOOKING_WINDOW_DAYS)
    if d < today:
        raise ApiError(422, "DATE_IN_PAST", "不能選擇已經過去的日期")
    if d > last:
        raise ApiError(422, "DATE_OUT_OF_RANGE", f"只能選擇今天起 {config.ROOM_BOOKING_WINDOW_DAYS} 天內的日期")


def check_time(value: str | None, label: str) -> str:
    if not value or not TIME_RE.match(value):
        raise ApiError(422, "INVALID_TIME", f"{label}格式錯誤，請使用 HH:MM")
    if mins(value) % config.ROOM_SLOT_MINUTES:
        raise ApiError(422, "INVALID_TIME", f"{label}必須是整點或半點")
    return value


def check_slot(start: str, end: str) -> None:
    check_time(start, "開始時間")
    check_time(end, "結束時間")
    if start >= end:
        raise ApiError(422, "INVALID_TIME_RANGE", "結束時間必須晚於開始時間")
    if start < config.ROOM_OPEN_TIME or end > config.ROOM_CLOSE_TIME:
        raise ApiError(422, "OUTSIDE_OPEN_HOURS",
                       f"討論室開放時間為 {config.ROOM_OPEN_TIME}～{config.ROOM_CLOSE_TIME}")


def parse_deadline(value: str | None) -> datetime:
    if not value:
        raise ApiError(422, "INVALID_DEADLINE", "請填寫招募截止時間")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(422, "INVALID_DEADLINE", "招募截止時間格式錯誤")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)      # 沒有時區時視為台灣時間
    return dt.astimezone(timezone.utc).replace(second=0, microsecond=0)


def fmt_local(iso: str) -> str:
    return clock.parse(iso).astimezone(TZ).strftime("%m/%d %H:%M")


def when_text(g) -> str:
    d = date.fromisoformat(g["activity_date"])
    return f"{d.month}/{d.day} {g['start_time']}～{g['end_time']}"


# ---------------------------------------------------------------------------
# 共用
# ---------------------------------------------------------------------------

def notify(conn, user_id, ntype, title, body, *, link=None, at=None):
    conn.execute(
        "INSERT INTO notification(user_id, type, title, body, created_at, link) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, ntype, title, body, clock.iso(at or clock.now()), link),
    )


def log(conn, action, user_id, detail, at):
    conn.execute(
        "INSERT INTO activity_log(user_id, actor_id, action, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, user_id, action, detail, clock.iso(at)),
    )


def _require_student(user):
    if user["role"] != "student":
        raise ApiError(403, "STUDENT_ONLY", "此操作僅限學生帳號使用")


def _link(group_id) -> str:
    return f"#/groups/{group_id}"


def joined_member_ids(conn, group_id) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT user_id FROM group_member WHERE group_id = ? AND member_status = 'joined' ORDER BY joined_at, id",
        (group_id,)).fetchall()]


def member_count(conn, group_id) -> int:
    return conn.execute("SELECT COUNT(*) FROM group_member WHERE group_id = ? AND member_status = 'joined'",
                        (group_id,)).fetchone()[0]


GROUP_SELECT = """
    SELECT g.*, u.name AS organizer_name, l.name AS library_name,
           r.room_no, r.room_name, r.capacity, r.min_people,
           (SELECT COUNT(*) FROM group_member m WHERE m.group_id = g.group_id AND m.member_status = 'joined')
               AS member_count,
           b.booking_id, b.booking_status, b.status_note AS booking_note, b.external_ref,
           b.updated_at AS booking_updated_at,
           c.chat_id,
           (SELECT m.member_status FROM group_member m WHERE m.group_id = g.group_id AND m.user_id = ?) AS my_status
    FROM group_invitation g
    JOIN users u ON u.user_id = g.organizer_id
    JOIN library l ON l.library_id = g.library_id
    JOIN discussion_room r ON r.room_id = g.room_id
    LEFT JOIN room_booking b ON b.group_id = g.group_id
    LEFT JOIN group_chat c ON c.group_id = g.group_id
"""


def _get_group_row(conn, group_id, viewer_id=0):
    return conn.execute(GROUP_SELECT + " WHERE g.group_id = ?", (viewer_id, group_id)).fetchone()


VENUE = {
    None: ("none", "尚未申請場地（成團後才會送出預約申請）", "neutral"),
    "pending": ("pending", "已成團，待確認場地預約", "warn"),
    "confirmed": ("confirmed", "場地預約已確認", "good"),
    "failed": ("failed", "場地預約失敗", "critical"),
    "cancelled": ("cancelled", "場地預約已取消", "neutral"),
}


def describe_group(row, viewer, now) -> dict:
    """序列化揪團，並計算招募狀態與目前使用者可執行的動作（皆由後端判斷）。"""
    now_iso = clock.iso(now)
    status = row["status"]
    count = row["member_count"]
    is_member = row["my_status"] == "joined"
    is_organizer = row["organizer_id"] == viewer["user_id"]
    started = now_iso >= row["starts_at"]
    ended = now_iso >= row["ends_at"]
    deadline_passed = now_iso >= row["recruitment_deadline"]
    full = count >= row["max_members"]
    # 成團即停止招募：只有「招募中」的揪團可以加入
    recruitment_open = status == "recruiting" and not deadline_passed and not full and not started

    if status == "cancelled":
        label, tone = "已取消", "neutral"
    elif status == "failed":
        label, tone = "未成團", "critical"
    elif status == "recruiting":
        label, tone = ("招募截止", "neutral") if deadline_passed else ("招募中", "info")
    elif ended:
        label, tone = "活動已結束", "neutral"
    elif started:
        label, tone = "活動進行中", "good"
    else:
        label, tone = "已成團", "good"

    venue_code, venue_label, venue_tone = VENUE.get(row["booking_status"], VENUE[None])
    if status == "failed":
        venue_label = "未成團，不會申請場地"

    join_block = None
    if viewer["role"] != "student":
        join_block = "館員帳號不能加入揪團"
    elif is_member:
        join_block = "你已經是這個揪團的成員"
    elif status == "cancelled":
        join_block = "此揪團已取消"
    elif status == "failed":
        join_block = "此揪團未成團，已停止招募"
    elif status == "formed":
        join_block = "此揪團已成團，已停止招募"
    elif deadline_passed or started:
        join_block = "招募已截止"
    elif full:
        join_block = "人數已達上限"

    return {
        "group_id": row["group_id"],
        "group_name": row["group_name"],
        "organizer": {"user_id": row["organizer_id"], "name": row["organizer_name"]},
        "library_id": row["library_id"],
        "library_name": row["library_name"],
        "room": {"room_id": row["room_id"], "room_no": row["room_no"], "room_name": row["room_name"],
                 "capacity": row["capacity"], "min_people": row["min_people"]},
        "activity_date": row["activity_date"],
        "start_time": row["start_time"],
        "end_time": row["end_time"],
        "starts_at": row["starts_at"],
        "ends_at": row["ends_at"],
        "min_members": row["min_members"],
        "max_members": row["max_members"],
        "member_count": count,
        "description": row["description"],
        "recruitment_deadline": row["recruitment_deadline"],
        "status": status,
        "status_label": label,
        "status_tone": tone,
        "phase": "ended" if ended else "ongoing" if started else "upcoming",
        "recruitment_open": recruitment_open,
        "is_full": full,
        "created_at": row["created_at"],
        "formed_at": row["formed_at"],
        "closed_at": row["closed_at"],
        "venue": {"status": venue_code, "label": venue_label, "tone": venue_tone,
                  "note": row["booking_note"], "external_ref": row["external_ref"],
                  "updated_at": row["booking_updated_at"], "booking_id": row["booking_id"]},
        "has_chat": row["chat_id"] is not None,
        "me": {
            "is_member": is_member,
            "is_organizer": is_organizer,
            "can_join": join_block is None,
            "join_block_reason": join_block,
            "can_leave": is_member and not is_organizer and status == "recruiting" and not started,
            "can_cancel": is_organizer and status in ACTIVE_GROUP and not started,
            "can_chat": is_member and row["chat_id"] is not None,
            "can_send": is_member and row["chat_id"] is not None and status == "formed",
        },
    }


# ---------------------------------------------------------------------------
# 討論室與可預約時段
# ---------------------------------------------------------------------------

def busy_blocks(conn, room_ids, date_str) -> dict[int, list[dict]]:
    """某日各討論室已被占用的時段：有效預約（測試資料）＋進行中的揪團。"""
    blocks = {rid: [] for rid in room_ids}
    if not room_ids:
        return blocks
    marks = ",".join("?" for _ in room_ids)
    for b in conn.execute(
        f"SELECT room_id, start_time, end_time, booking_status FROM room_booking "
        f"WHERE booking_date = ? AND booking_status IN ('pending', 'confirmed') AND source = 'mock_external' "
        f"AND room_id IN ({marks})", (date_str, *room_ids)).fetchall():
        blocks[b["room_id"]].append({"start": b["start_time"], "end": b["end_time"], "kind": "booked",
                                     "label": "已被預約（測試資料）"})
    # 揪團成團後的預約與揪團本身是同一段時間，以揪團呈現即可
    for g in conn.execute(
        f"SELECT group_id, group_name, status, room_id, start_time, end_time FROM group_invitation "
        f"WHERE activity_date = ? AND status IN ('recruiting', 'formed') AND room_id IN ({marks})",
        (date_str, *room_ids)).fetchall():
        blocks[g["room_id"]].append({
            "start": g["start_time"], "end": g["end_time"], "kind": "group", "group_id": g["group_id"],
            "group_status": g["status"],
            "label": f"揪團{'招募中' if g['status'] == 'recruiting' else '已成團'}：{g['group_name']}",
        })
    for v in blocks.values():
        v.sort(key=lambda x: x["start"])
    return blocks


def free_ranges(blocks, d: date, now: datetime) -> list[dict]:
    start = mins(config.ROOM_OPEN_TIME)
    end = mins(config.ROOM_CLOSE_TIME)
    if d == local_today(now):
        local = now.astimezone(TZ)
        cur = local.hour * 60 + local.minute
        slot = config.ROOM_SLOT_MINUTES
        start = max(start, -(-cur // slot) * slot)    # 今天：從下一個整點／半點開始
    ranges = []
    cursor = start
    for b in blocks:
        bs, be = mins(b["start"]), mins(b["end"])
        if bs > cursor:
            ranges.append((cursor, min(bs, end)))
        cursor = max(cursor, be)
    if cursor < end:
        ranges.append((cursor, end))
    return [{"start": hhmm(s), "end": hhmm(e)} for s, e in ranges if e - s >= config.ROOM_SLOT_MINUTES]


def room_is_free(conn, room_id, date_str, start, end) -> bool:
    return conn.execute(
        """SELECT NOT EXISTS (
               SELECT 1 FROM group_invitation g WHERE g.room_id = ? AND g.activity_date = ?
               AND g.status IN ('recruiting', 'formed') AND g.start_time < ? AND ? < g.end_time)
           AND NOT EXISTS (
               SELECT 1 FROM room_booking b WHERE b.room_id = ? AND b.booking_date = ?
               AND b.booking_status IN ('pending', 'confirmed') AND b.start_time < ? AND ? < b.end_time)""",
        (room_id, date_str, end, start, room_id, date_str, end, start)).fetchone()[0] == 1


def meta(conn) -> dict:
    now = clock.now()
    today = local_today(now)
    libs = conn.execute(
        "SELECT l.library_id, l.name, COUNT(r.room_id) AS room_count, MAX(r.capacity) AS max_capacity "
        "FROM library l JOIN discussion_room r ON r.library_id = l.library_id AND r.is_active = 1 "
        "GROUP BY l.library_id ORDER BY l.sort_order, l.library_id").fetchall()
    return {
        "server_time": clock.iso(now),
        "today": today.isoformat(),
        "last_date": (today + timedelta(days=config.ROOM_BOOKING_WINDOW_DAYS)).isoformat(),
        "data_source": config.ROOM_DATA_SOURCE,
        "is_live": get_gateway().is_live,
        "open_time": config.ROOM_OPEN_TIME,
        "close_time": config.ROOM_CLOSE_TIME,
        "slot_minutes": config.ROOM_SLOT_MINUTES,
        "min_duration_minutes": config.GROUP_MIN_DURATION_MINUTES,
        "max_duration_minutes": config.GROUP_MAX_DURATION_MINUTES,
        "max_members_limit": config.GROUP_MAX_MEMBERS_LIMIT,
        "libraries": [dict(r) for r in libs],
    }


def list_rooms(conn, viewer, *, library_id=None, date_str=None, start=None, end=None, min_capacity=None) -> dict:
    now = clock.now()
    d = parse_date(date_str, now)
    check_window(d, now)
    slot = None
    if start or end:
        if not (start and end):
            raise ApiError(422, "INVALID_TIME_RANGE", "依時段篩選時請同時選擇開始與結束時間")
        check_slot(start, end)
        slot = (start, end)
    sql = ("SELECT r.*, l.name AS library_name FROM discussion_room r JOIN library l ON l.library_id = r.library_id "
           "WHERE r.is_active = 1")
    args = []
    if library_id:
        sql += " AND r.library_id = ?"
        args.append(library_id)
    if min_capacity:
        sql += " AND r.capacity >= ?"
        args.append(min_capacity)
    rooms = conn.execute(sql + " ORDER BY l.sort_order, r.room_no", args).fetchall()
    blocks = busy_blocks(conn, [r["room_id"] for r in rooms], d.isoformat())
    items = []
    for r in rooms:
        b = blocks[r["room_id"]]
        free = free_ranges(b, d, now)
        slot_ok = None
        if slot:
            slot_ok = any(f["start"] <= slot[0] and slot[1] <= f["end"] for f in free)
        open_groups = [{"group_id": x["group_id"], "label": x["label"], "start": x["start"], "end": x["end"]}
                       for x in b if x["kind"] == "group" and x["group_status"] == "recruiting"]
        if slot is not None:
            st = ("available", "此時段可預約") if slot_ok else ("unavailable", "此時段已被占用")
        else:
            st = ("available", f"尚有 {len(free)} 個空檔可預約") if free else ("full", "本日已無空檔")
        items.append({
            "room_id": r["room_id"], "library_id": r["library_id"], "library_name": r["library_name"],
            "room_no": r["room_no"], "room_name": r["room_name"], "capacity": r["capacity"],
            "min_people": r["min_people"],
            "description": r["description"],
            "date": d.isoformat(),
            "free_ranges": free,
            "busy": b,
            "booking_status": st[0],
            "booking_status_label": st[1],
            "slot_available": slot_ok,
            "open_groups": open_groups,
            "open_for_group": bool(open_groups),
        })
    return {"server_time": clock.iso(now), "date": d.isoformat(), "slot": {"start": start, "end": end} if slot else None,
            "data_source": config.ROOM_DATA_SOURCE, "is_live": get_gateway().is_live,
            "open_time": config.ROOM_OPEN_TIME, "close_time": config.ROOM_CLOSE_TIME, "rooms": items}


def _pick_room(conn, library_id, date_str, start, end, max_members, min_members=None):
    """容量 >= 最高人數；有給最低成團人數時，討論室的最低報到人數也必須 <= 最低成團人數。"""
    rooms = conn.execute(
        "SELECT * FROM discussion_room WHERE library_id = ? AND is_active = 1 AND capacity >= ? "
        "AND min_people <= ? ORDER BY capacity, min_people, room_no",
        (library_id, max_members, min_members if min_members is not None else max_members)).fetchall()
    for r in rooms:
        if room_is_free(conn, r["room_id"], date_str, start, end):
            return r
    return None


def recommend_room(conn, *, library_id, date_str, start, end, max_members, min_members=None) -> dict:
    now = clock.now()
    d = parse_date(date_str, now)
    check_window(d, now)
    check_slot(start, end)
    r = _pick_room(conn, library_id, d.isoformat(), start, end, max_members, min_members)
    if not r:
        return {"room": None, "message": NO_ROOM_MESSAGE}
    return {"room": {"room_id": r["room_id"], "room_no": r["room_no"], "room_name": r["room_name"],
                     "capacity": r["capacity"], "min_people": r["min_people"]},
            "message": f"推薦 {r['room_name']}（{r['room_no']}，{r['min_people']}～{r['capacity']} 人）"}


# ---------------------------------------------------------------------------
# 排程：截止未成團、截止前提醒、活動前提醒
# ---------------------------------------------------------------------------

def needs_group_sweep(conn, now=None) -> bool:
    now = now or clock.now()
    n = clock.iso(now)
    d_soon = clock.iso(now + timedelta(minutes=config.GROUP_DEADLINE_REMINDER_MINUTES))
    a_soon = clock.iso(now + timedelta(minutes=config.GROUP_ACTIVITY_REMINDER_MINUTES))
    row = conn.execute(
        "SELECT 1 FROM group_invitation WHERE "
        "(status = 'recruiting' AND recruitment_deadline <= ?) "
        "OR (status = 'recruiting' AND deadline_reminded = 0 AND recruitment_deadline <= ?) "
        "OR (status = 'formed' AND activity_reminded = 0 AND starts_at <= ?) LIMIT 1",
        (n, d_soon, a_soon)).fetchone()
    return row is not None


def group_sweep(conn, now=None) -> dict:
    """必須在交易內呼叫。"""
    now = now or clock.now()
    n = clock.iso(now)
    result = {"failed": 0, "deadline_reminded": 0, "activity_reminded": 0}

    # 1) 招募截止仍未達最低人數 → 未成團（達標的揪團在加入當下就已成團）
    for g in conn.execute(GROUP_SELECT + " WHERE g.status = 'recruiting' AND g.recruitment_deadline <= ?",
                          (0, n)).fetchall():
        conn.execute("UPDATE group_invitation SET status = 'failed', closed_at = ? WHERE group_id = ?",
                     (n, g["group_id"]))
        for uid in joined_member_ids(conn, g["group_id"]):
            notify(conn, uid, "group_failed", f"揪團未成團：{g['group_name']}",
                   f"「{g['group_name']}」招募已截止，參與人數 {g['member_count']} 人，未達最低成團人數 "
                   f"{g['min_members']} 人，此揪團不會成立，也不會申請討論室。", link=_link(g["group_id"]), at=now)
        log(conn, "group_failed", g["organizer_id"], f"揪團 #{g['group_id']} 未成團", now)
        result["failed"] += 1

    # 2) 招募即將截止
    d_soon = clock.iso(now + timedelta(minutes=config.GROUP_DEADLINE_REMINDER_MINUTES))
    for g in conn.execute(GROUP_SELECT + " WHERE g.status = 'recruiting' AND g.deadline_reminded = 0 "
                          "AND g.recruitment_deadline > ? AND g.recruitment_deadline <= ?", (0, n, d_soon)).fetchall():
        conn.execute("UPDATE group_invitation SET deadline_reminded = 1 WHERE group_id = ?", (g["group_id"],))
        lack = g["min_members"] - g["member_count"]
        for uid in joined_member_ids(conn, g["group_id"]):
            notify(conn, uid, "group_deadline_soon", f"揪團即將截止：{g['group_name']}",
                   f"「{g['group_name']}」將於 {fmt_local(g['recruitment_deadline'])} 截止招募，目前 "
                   f"{g['member_count']} 人，還差 {lack} 人成團。", link=_link(g["group_id"]), at=now)
        result["deadline_reminded"] += 1

    # 3) 活動即將開始
    a_soon = clock.iso(now + timedelta(minutes=config.GROUP_ACTIVITY_REMINDER_MINUTES))
    for g in conn.execute(GROUP_SELECT + " WHERE g.status = 'formed' AND g.activity_reminded = 0 "
                          "AND g.starts_at <= ?", (0, a_soon)).fetchall():
        conn.execute("UPDATE group_invitation SET activity_reminded = 1 WHERE group_id = ?", (g["group_id"],))
        if g["starts_at"] <= n:
            continue    # 已經開始（例如伺服器停機期間）就不再提醒
        venue = VENUE.get(g["booking_status"], VENUE[None])[1]
        for uid in joined_member_ids(conn, g["group_id"]):
            notify(conn, uid, "group_activity_soon", f"活動即將開始：{g['group_name']}",
                   f"「{g['group_name']}」將於 {when_text(g)} 在{g['library_name']} {g['room_name']}"
                   f"（{g['room_no']}）舉行。場地狀態：{venue}。", link=_link(g["group_id"]), at=now)
        result["activity_reminded"] += 1
    return result


def run_group_sweep(conn, now=None) -> dict:
    if not needs_group_sweep(conn, now):
        return {"failed": 0, "deadline_reminded": 0, "activity_reminded": 0}
    with transaction(conn):
        return group_sweep(conn, now)


# ---------------------------------------------------------------------------
# 發起、加入、退出、取消
# ---------------------------------------------------------------------------

def _schedule_conflict(conn, user_id, date_str, start, end, exclude_group=None):
    return conn.execute(
        "SELECT g.group_name, g.start_time, g.end_time FROM group_invitation g "
        "JOIN group_member m ON m.group_id = g.group_id AND m.user_id = ? AND m.member_status = 'joined' "
        "WHERE g.status IN ('recruiting', 'formed') AND g.activity_date = ? "
        "AND g.start_time < ? AND ? < g.end_time AND g.group_id IS NOT ?",
        (user_id, date_str, end, start, exclude_group)).fetchone()


def _min_people_message(room) -> str:
    return (f"依圖書館討論空間借用規定，{room['room_name']}（{room['room_no']}）須 {room['min_people']}～"
            f"{room['capacity']} 人使用，最低成團人數不能少於 {room['min_people']} 人")


def create_group(conn, user, data: dict) -> dict:
    _require_student(user)
    now = clock.now()
    name = (data.get("group_name") or "").strip()
    if not 1 <= len(name) <= 60:
        raise ApiError(422, "INVALID_NAME", "揪團名稱需為 1～60 個字")
    description = (data.get("description") or "").strip()
    if len(description) > 500:
        raise ApiError(422, "INVALID_DESCRIPTION", "活動說明最多 500 字")
    d = parse_date(data.get("activity_date"), now)
    check_window(d, now)
    start, end = data.get("start_time"), data.get("end_time")
    check_slot(start, end)
    duration = mins(end) - mins(start)
    if not config.GROUP_MIN_DURATION_MINUTES <= duration <= config.GROUP_MAX_DURATION_MINUTES:
        raise ApiError(422, "INVALID_DURATION",
                       f"活動時間需為 {config.GROUP_MIN_DURATION_MINUTES // 60}～"
                       f"{config.GROUP_MAX_DURATION_MINUTES // 60} 小時")
    date_str = d.isoformat()
    starts_at, ends_at = to_utc(date_str, start), to_utc(date_str, end)
    if starts_at <= now:
        raise ApiError(422, "START_IN_PAST", "活動開始時間已經過去")
    try:
        min_m, max_m = int(data.get("min_members")), int(data.get("max_members"))
    except (TypeError, ValueError):
        raise ApiError(422, "INVALID_MEMBERS", "請填寫最低成團人數與最高參與人數")
    if min_m < 2:
        raise ApiError(422, "INVALID_MEMBERS", "最低成團人數至少 2 人（含發起人）")
    if max_m < min_m:
        raise ApiError(422, "INVALID_MEMBERS", "最高參與人數不能少於最低成團人數")
    if max_m > config.GROUP_MAX_MEMBERS_LIMIT:
        raise ApiError(422, "INVALID_MEMBERS", f"最高參與人數不能超過 {config.GROUP_MAX_MEMBERS_LIMIT} 人")
    deadline = parse_deadline(data.get("recruitment_deadline"))
    if deadline <= now:
        raise ApiError(422, "INVALID_DEADLINE", "招募截止時間必須晚於現在")
    if deadline > starts_at:
        raise ApiError(422, "INVALID_DEADLINE", "招募截止時間不能晚於活動開始時間")
    library_id = data.get("library_id")
    room_id = data.get("room_id")

    with transaction(conn):
        group_sweep(conn, now)
        lib = conn.execute("SELECT * FROM library WHERE library_id = ?", (library_id,)).fetchone()
        if not lib:
            raise ApiError(404, "LIBRARY_NOT_FOUND", "找不到此圖書館")
        clash = _schedule_conflict(conn, user["user_id"], date_str, start, end)
        if clash:
            raise ApiError(409, "SCHEDULE_CONFLICT",
                           f"你在同一時段已參加「{clash['group_name']}」（{clash['start_time']}～{clash['end_time']}）")
        if room_id:
            room = conn.execute("SELECT * FROM discussion_room WHERE room_id = ? AND is_active = 1",
                                (room_id,)).fetchone()
            if not room:
                raise ApiError(404, "ROOM_NOT_FOUND", "找不到此討論室")
            if room["library_id"] != lib["library_id"]:
                raise ApiError(422, "ROOM_LIBRARY_MISMATCH", "此討論室不屬於所選的圖書館")
            if room["capacity"] < max_m:
                raise ApiError(422, "ROOM_TOO_SMALL",
                               f"{room['room_name']}最多容納 {room['capacity']} 人，請降低最高參與人數或改選其他討論室")
            if min_m < room["min_people"]:
                raise ApiError(422, "ROOM_MIN_PEOPLE", _min_people_message(room))
            if not room_is_free(conn, room["room_id"], date_str, start, end):
                raise ApiError(409, "ROOM_TIME_CONFLICT", f"{room['room_name']}在此時段已被預約或已有其他揪團")
        else:
            room = _pick_room(conn, lib["library_id"], date_str, start, end, max_m, min_m)
            if not room:
                raise ApiError(409, "NO_ROOM_AVAILABLE", NO_ROOM_MESSAGE)
        try:
            cur = conn.execute(
                "INSERT INTO group_invitation(organizer_id, group_name, library_id, room_id, activity_date, "
                "start_time, end_time, starts_at, ends_at, min_members, max_members, description, "
                "recruitment_deadline, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'recruiting', ?)",
                (user["user_id"], name, lib["library_id"], room["room_id"], date_str, start, end,
                 clock.iso(starts_at), clock.iso(ends_at), min_m, max_m, description, clock.iso(deadline),
                 clock.iso(now)))
        except sqlite3.IntegrityError as exc:
            if "ROOM_TIME_CONFLICT" in str(exc):
                raise ApiError(409, "ROOM_TIME_CONFLICT", "此討論室在該時段已被預約或已有其他揪團")
            if "ROOM_MIN_PEOPLE" in str(exc):
                raise ApiError(422, "ROOM_MIN_PEOPLE", _min_people_message(room))
            raise
        gid = cur.lastrowid
        # 發起人自動成為第一位團員並計入人數
        conn.execute("INSERT INTO group_member(group_id, user_id, joined_at, member_status, member_role) "
                     "VALUES (?, ?, ?, 'joined', 'organizer')", (gid, user["user_id"], clock.iso(now)))
        log(conn, "group_create", user["user_id"], f"發起揪團 #{gid}「{name}」", now)
    return get_group(conn, user, gid)


def _form_group(conn, g, now):
    """達到最低成團人數：已成團 → 建立群組聊天室 → 送出場地預約申請 → 通知所有成員。"""
    n = clock.iso(now)
    conn.execute("UPDATE group_invitation SET status = 'formed', formed_at = ? WHERE group_id = ? "
                 "AND status = 'recruiting'", (n, g["group_id"]))
    conn.execute("INSERT INTO group_chat(group_id, created_at) VALUES (?, ?)", (g["group_id"], n))

    # 成團後確認場地是否仍可預約；資料庫觸發器保證同一時段不會有兩筆有效預約
    result = get_gateway().request_booking(dict(g))
    status = result["status"] if result["status"] in ("pending", "confirmed", "failed") else "pending"
    note = result.get("note")
    args = (g["room_id"], g["organizer_id"], g["group_id"], g["activity_date"], g["start_time"], g["end_time"])
    try:
        conn.execute(
            "INSERT INTO room_booking(room_id, organizer_id, group_id, booking_date, start_time, end_time, "
            "booking_status, source, external_ref, status_note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'group', ?, ?, ?, ?)",
            (*args, status, result.get("external_ref"), note, n, n))
    except sqlite3.IntegrityError as exc:
        if "ROOM_DOUBLE_BOOKED" not in str(exc):
            raise
        status = "failed"
        conn.execute(
            "INSERT INTO room_booking(room_id, organizer_id, group_id, booking_date, start_time, end_time, "
            "booking_status, source, status_note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'failed', 'group', ?, ?, ?)",
            (*args, "成團時確認場地：該時段已被其他預約占用", n, n))

    venue = VENUE[status][1]
    members = joined_member_ids(conn, g["group_id"])
    for uid in members:
        notify(conn, uid, "group_formed", f"揪團成功成團：{g['group_name']}",
               f"「{g['group_name']}」已達最低成團人數 {g['min_members']} 人，已停止招募，群組聊天室已開放。"
               f"地點：{g['library_name']} {g['room_name']}（{g['room_no']}），時間：{when_text(g)}。"
               f"提醒：成團不代表討論室已預約成功，目前場地狀態：{venue}，請至政大討論室預約系統完成預約。", link=_link(g["group_id"]), at=now)
        if status == "failed":
            notify(conn, uid, "booking_failed", f"討論室預約失敗：{g['group_name']}",
                   f"「{g['group_name']}」成團後確認場地時，{g['room_name']}（{g['room_no']}）在 {when_text(g)} "
                   f"已被其他預約占用，請在群組中討論改期或更換場地。", link=_link(g["group_id"]), at=now)
        elif status == "confirmed":
            notify(conn, uid, "booking_confirmed", f"討論室預約成功：{g['group_name']}",
                   f"{g['room_name']}（{g['room_no']}）{when_text(g)} 已完成預約。", link=_link(g["group_id"]), at=now)
    log(conn, "group_formed", g["organizer_id"], f"揪團 #{g['group_id']} 成團（{len(members)} 人）", now)


def join_group(conn, user, group_id) -> dict:
    _require_student(user)
    now = clock.now()
    n = clock.iso(now)
    with transaction(conn):
        group_sweep(conn, now)
        g = _get_group_row(conn, group_id, user["user_id"])
        if not g:
            raise ApiError(404, "GROUP_NOT_FOUND", "找不到此揪團")
        if g["my_status"] == "joined":
            raise ApiError(409, "ALREADY_JOINED", "你已經加入這個揪團")
        if g["status"] == "cancelled":
            raise ApiError(409, "GROUP_CANCELLED", "此揪團已取消")
        if g["status"] == "failed":
            raise ApiError(409, "GROUP_FAILED", "此揪團未成團，已停止招募")
        if g["status"] == "formed":
            raise ApiError(409, "GROUP_FORMED", "此揪團已成團，已停止招募")
        if n >= g["recruitment_deadline"] or n >= g["starts_at"]:
            raise ApiError(409, "RECRUITMENT_CLOSED", "招募已截止，無法加入")
        if g["member_count"] >= g["max_members"]:
            raise ApiError(409, "GROUP_FULL", "人數已達上限，無法加入")
        clash = _schedule_conflict(conn, user["user_id"], g["activity_date"], g["start_time"], g["end_time"],
                                   exclude_group=group_id)
        if clash:
            raise ApiError(409, "SCHEDULE_CONFLICT",
                           f"你在同一時段已參加「{clash['group_name']}」（{clash['start_time']}～{clash['end_time']}）")
        try:
            if g["my_status"] == "left":
                conn.execute("UPDATE group_member SET member_status = 'joined', joined_at = ?, left_at = NULL "
                             "WHERE group_id = ? AND user_id = ?", (n, group_id, user["user_id"]))
            else:
                conn.execute("INSERT INTO group_member(group_id, user_id, joined_at) VALUES (?, ?, ?)",
                             (group_id, user["user_id"], n))
        except sqlite3.IntegrityError as exc:
            msg = str(exc)
            if "GROUP_FULL" in msg:
                raise ApiError(409, "GROUP_FULL", "人數已達上限，無法加入")
            if "GROUP_CLOSED" in msg:
                raise ApiError(409, "GROUP_CLOSED", "此揪團已停止招募（已成團、未成團或已取消）")
            raise ApiError(409, "ALREADY_JOINED", "你已經加入這個揪團")
        log(conn, "group_join", user["user_id"], f"加入揪團 #{group_id}「{g['group_name']}」", now)

        count = member_count(conn, group_id)
        if g["organizer_id"] != user["user_id"]:
            notify(conn, g["organizer_id"], "group_joined", f"有人加入你的揪團：{g['group_name']}",
                   f"{user['name']} 加入了「{g['group_name']}」，目前 {count} / {g['max_members']} 人"
                   f"（最低成團 {g['min_members']} 人）。", link=_link(group_id), at=now)
        # 達到最低成團人數 → 立即成團並停止招募（之後不再接受加入，也會從揪團大廳消失）
        formed_now = False
        if count >= g["min_members"]:
            _form_group(conn, g, now)
            formed_now = True
    res = get_group(conn, user, group_id)
    res["formed_now"] = formed_now
    return res


def leave_group(conn, user, group_id) -> dict:
    now = clock.now()
    with transaction(conn):
        group_sweep(conn, now)
        g = _get_group_row(conn, group_id, user["user_id"])
        if not g:
            raise ApiError(404, "GROUP_NOT_FOUND", "找不到此揪團")
        if g["my_status"] != "joined":
            raise ApiError(409, "NOT_MEMBER", "你不是這個揪團的成員")
        if g["organizer_id"] == user["user_id"]:
            raise ApiError(409, "ORGANIZER_CANNOT_LEAVE", "發起人不能退出，如需停止請使用「取消揪團」")
        if g["status"] != "recruiting":
            raise ApiError(409, "CANNOT_LEAVE", "揪團已成團或已結束，無法退出（成員紀錄會保留）")
        conn.execute("UPDATE group_member SET member_status = 'left', left_at = ? WHERE group_id = ? AND user_id = ?",
                     (clock.iso(now), group_id, user["user_id"]))
        log(conn, "group_leave", user["user_id"], f"退出揪團 #{group_id}「{g['group_name']}」", now)
        notify(conn, g["organizer_id"], "group_left", f"有人退出你的揪團：{g['group_name']}",
               f"{user['name']} 退出了「{g['group_name']}」，目前 {g['member_count'] - 1} 人。",
               link=_link(group_id), at=now)
    return get_group(conn, user, group_id)


def cancel_group(conn, user, group_id) -> dict:
    now = clock.now()
    n = clock.iso(now)
    with transaction(conn):
        group_sweep(conn, now)
        g = _get_group_row(conn, group_id, user["user_id"])
        if not g:
            raise ApiError(404, "GROUP_NOT_FOUND", "找不到此揪團")
        if g["organizer_id"] != user["user_id"]:
            raise ApiError(403, "NOT_ORGANIZER", "只有發起人可以取消揪團")
        if g["status"] not in ACTIVE_GROUP:
            raise ApiError(409, "INVALID_STATE", "此揪團已經結束招募，無法取消")
        if n >= g["starts_at"]:
            raise ApiError(409, "ACTIVITY_STARTED", "活動已經開始，無法取消")
        conn.execute("UPDATE group_invitation SET status = 'cancelled', closed_at = ? WHERE group_id = ?", (n, group_id))
        conn.execute("UPDATE room_booking SET booking_status = 'cancelled', updated_at = ?, "
                     "status_note = '發起人取消揪團' WHERE group_id = ? AND booking_status IN ('pending', 'confirmed')",
                     (n, group_id))
        for uid in joined_member_ids(conn, group_id):
            if uid != user["user_id"]:
                notify(conn, uid, "group_cancelled", f"揪團已取消：{g['group_name']}",
                       f"發起人已取消「{g['group_name']}」（{when_text(g)}）。歷史紀錄與聊天內容仍會保留。",
                       link=_link(group_id), at=now)
        log(conn, "group_cancel", user["user_id"], f"取消揪團 #{group_id}「{g['group_name']}」", now)
    return get_group(conn, user, group_id)


# ---------------------------------------------------------------------------
# 查詢
# ---------------------------------------------------------------------------

def _member_info(row) -> dict:
    """成員資料：學號取政大信箱 @ 前面的部分；尚未綁定信箱的帳號用註冊時的學號。信箱本身不外流。"""
    m = dict(row)
    email = m.pop("email", None)
    student_no = m.pop("student_no", None) or ""
    m["student_id"] = email.split("@")[0] if email else student_no.split("@")[0]
    return m


def get_group(conn, viewer, group_id) -> dict:
    now = clock.now()
    g = _get_group_row(conn, group_id, viewer["user_id"])
    if not g:
        raise ApiError(404, "GROUP_NOT_FOUND", "找不到此揪團")
    info = describe_group(g, viewer, now)
    # 成員名單只給成員與館員看；其他同學只看到人數與發起人
    if info["me"]["is_member"] or viewer["role"] == "admin":
        rows = conn.execute(
            "SELECT m.user_id, m.joined_at, m.member_status, m.member_role, m.left_at, u.name, "
            "u.email, u.student_no "
            "FROM group_member m JOIN users u ON u.user_id = m.user_id WHERE m.group_id = ? "
            "ORDER BY m.member_role = 'organizer' DESC, m.joined_at, m.id", (group_id,)).fetchall()
        members = [_member_info(r) for r in rows]
        info["members"] = [m for m in members if m["member_status"] == "joined"]
        info["member_history"] = members
    else:
        info["members"] = None
    return info


def lobby(conn, viewer, *, library_id=None, date_str=None, q=None) -> dict:
    """揪團大廳只列出「招募中」的揪團：已成團、招募已截止、未成團、已取消的都不顯示
    （成員仍可從「我的揪團」或連結查看）。"""
    now = clock.now()
    sql = GROUP_SELECT + " WHERE g.status = 'recruiting' AND g.recruitment_deadline > ?"
    args = [viewer["user_id"], clock.iso(now)]
    if library_id:
        sql += " AND g.library_id = ?"
        args.append(library_id)
    if date_str:
        sql += " AND g.activity_date = ?"
        args.append(parse_date(date_str, now).isoformat())
    if q:
        sql += " AND (g.group_name LIKE ? OR g.description LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    rows = conn.execute(sql + " ORDER BY g.starts_at, g.group_id LIMIT 200", args).fetchall()
    items = [describe_group(r, viewer, now) for r in rows]
    return {"server_time": clock.iso(now), "items": items}


def my_groups(conn, user) -> dict:
    now = clock.now()
    rows = conn.execute(
        GROUP_SELECT + " WHERE EXISTS (SELECT 1 FROM group_member m WHERE m.group_id = g.group_id "
        "AND m.user_id = ? AND m.member_status = 'joined') ORDER BY g.starts_at DESC, g.group_id DESC",
        (user["user_id"], user["user_id"])).fetchall()
    return {"server_time": clock.iso(now), "items": [describe_group(r, user, now) for r in rows]}


# ---------------------------------------------------------------------------
# 群組聊天室
# ---------------------------------------------------------------------------

def _chat_access(conn, user, group_id):
    g = _get_group_row(conn, group_id, user["user_id"])
    if not g:
        raise ApiError(404, "GROUP_NOT_FOUND", "找不到此揪團")
    if g["my_status"] != "joined":
        raise ApiError(403, "NOT_MEMBER", "只有群組成員可以查看聊天室")
    if g["chat_id"] is None:
        raise ApiError(409, "GROUP_NOT_FORMED", "尚未成團，群組聊天室尚未開放")
    return g


def list_messages(conn, user, group_id, *, after_id=0, limit=200) -> dict:
    g = _chat_access(conn, user, group_id)
    base = ("SELECT m.message_id, m.content, m.sent_at, m.sender_id, u.name AS sender_name "
            "FROM chat_message m JOIN users u ON u.user_id = m.sender_id WHERE m.chat_id = ?")
    if after_id:
        rows = conn.execute(base + " AND m.message_id > ? ORDER BY m.message_id LIMIT ?",
                            (g["chat_id"], after_id, limit)).fetchall()
    else:
        rows = conn.execute(f"SELECT * FROM ({base} ORDER BY m.message_id DESC LIMIT ?) ORDER BY message_id",
                            (g["chat_id"], limit)).fetchall()
    items = [{**dict(r), "is_mine": r["sender_id"] == user["user_id"]} for r in rows]
    return {"chat_id": g["chat_id"], "can_send": g["status"] == "formed", "items": items}


def send_message(conn, user, group_id, content: str) -> dict:
    text = (content or "").strip()
    if not text:
        raise ApiError(422, "EMPTY_MESSAGE", "訊息不能是空白")
    if len(text) > 1000:
        raise ApiError(422, "MESSAGE_TOO_LONG", "訊息最多 1000 字")
    now = clock.now()
    with transaction(conn):
        g = _chat_access(conn, user, group_id)
        if g["status"] != "formed":
            raise ApiError(409, "CHAT_READ_ONLY", "此揪團已取消，聊天室僅供查看")
        try:
            cur = conn.execute("INSERT INTO chat_message(chat_id, sender_id, content, sent_at) VALUES (?, ?, ?, ?)",
                               (g["chat_id"], user["user_id"], text, clock.iso(now)))
        except sqlite3.IntegrityError as exc:
            if "NOT_MEMBER" in str(exc):
                raise ApiError(403, "NOT_MEMBER", "只有群組成員可以發送訊息")
            raise
    return {"message_id": cur.lastrowid, "content": text, "sent_at": clock.iso(now), "sender_id": user["user_id"],
            "sender_name": user["name"], "is_mine": True}


# ---------------------------------------------------------------------------
# 館員：場地預約確認（尚未串接學校系統前的人工流程）
# ---------------------------------------------------------------------------

def list_bookings(conn, *, status=None) -> dict:
    sql = """
        SELECT b.*, g.group_name, g.status AS group_status, g.min_members, g.max_members,
               (SELECT COUNT(*) FROM group_member m WHERE m.group_id = g.group_id AND m.member_status = 'joined')
                   AS member_count,
               r.room_no, r.room_name, l.name AS library_name, u.name AS organizer_name,
               rv.name AS reviewer_name
        FROM room_booking b
        JOIN group_invitation g ON g.group_id = b.group_id
        JOIN discussion_room r ON r.room_id = b.room_id
        JOIN library l ON l.library_id = r.library_id
        JOIN users u ON u.user_id = b.organizer_id
        LEFT JOIN users rv ON rv.user_id = b.reviewed_by
        WHERE b.source = 'group'
    """
    args = []
    if status:
        sql += " AND b.booking_status = ?"
        args.append(status)
    rows = conn.execute(sql + " ORDER BY b.booking_status <> 'pending', b.booking_date, b.start_time", args).fetchall()
    return {"items": [dict(r) for r in rows]}


def review_booking(conn, admin, booking_id, action, *, external_ref=None, note=None) -> dict:
    if action not in ("confirm", "reject"):
        raise ApiError(422, "INVALID_ACTION", "action 必須是 confirm 或 reject")
    now = clock.now()
    n = clock.iso(now)
    note = (note or "").strip() or None
    with transaction(conn):
        b = conn.execute("SELECT * FROM room_booking WHERE booking_id = ? AND source = 'group'", (booking_id,)).fetchone()
        if not b:
            raise ApiError(404, "BOOKING_NOT_FOUND", "找不到此預約")
        if b["booking_status"] != "pending":
            raise ApiError(409, "BOOKING_NOT_PENDING", "此預約不是待確認狀態")
        g = _get_group_row(conn, b["group_id"])
        if action == "confirm":
            conn.execute("UPDATE room_booking SET booking_status = 'confirmed', external_ref = ?, status_note = ?, "
                         "reviewed_by = ?, updated_at = ? WHERE booking_id = ?",
                         ((external_ref or "").strip() or None, note, admin["user_id"], n, booking_id))
            ntype, title = "booking_confirmed", f"討論室預約成功：{g['group_name']}"
            body = (f"館員已確認「{g['group_name']}」的場地預約：{g['library_name']} {g['room_name']}"
                    f"（{g['room_no']}），{when_text(g)}。")
        else:
            conn.execute("UPDATE room_booking SET booking_status = 'failed', status_note = ?, reviewed_by = ?, "
                         "updated_at = ? WHERE booking_id = ?",
                         (note or "館員確認此時段無法預約", admin["user_id"], n, booking_id))
            ntype, title = "booking_failed", f"討論室預約失敗：{g['group_name']}"
            body = (f"「{g['group_name']}」在 {g['room_name']}（{g['room_no']}）{when_text(g)} 的場地預約未成功"
                    + (f"，原因：{note}" if note else "") + "。請在群組中討論改期或更換場地。")
        for uid in joined_member_ids(conn, g["group_id"]):
            notify(conn, uid, ntype, title, body, link=_link(g["group_id"]), at=now)
        log(conn, f"booking_{action}", admin["user_id"], f"場地預約 #{booking_id}：{action}", now)
    return {"booking_id": booking_id, "booking_status": "confirmed" if action == "confirm" else "failed"}
