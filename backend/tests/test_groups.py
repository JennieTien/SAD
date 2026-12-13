"""討論室揪團：驗收測試 T1–T12 與其他規則。

- 活動日期使用「今天起第 10 天」：seed 的模擬預約只到第 7 天，因此這些時段一定空閒、結果可重現。
- 時間經過以 clock.advance() 模擬；排程以 group_sweep_once() 直接執行，不經過任何 API。
- 權杖由測試直接寫入（有效期一年），快轉多天後仍可使用。
"""
import sqlite3
import threading
from datetime import timedelta

import pytest

from app import clock, group_services as gs
from app.main import group_sweep_once
from app.security import hash_token, new_token
from conftest import seat_qr


# ---------------------------------------------------------------- helpers

def day(n=10):
    return (gs.local_today(clock.now()) + timedelta(days=n)).isoformat()


def advance_to(date_str, hm):
    """把時鐘快轉到指定的台灣時間（日期需在快轉前先算好）。"""
    clock.advance(seconds=int((gs.to_utc(date_str, hm) - clock.now()).total_seconds()))


@pytest.fixture
def lib(conn):
    return lambda code: conn.execute("SELECT library_id FROM library WHERE code = ?", (code,)).fetchone()[0]


@pytest.fixture
def room(conn):
    return lambda room_no: conn.execute("SELECT room_id FROM discussion_room WHERE room_no = ?",
                                        (room_no,)).fetchone()[0]


@pytest.fixture
def who(conn):
    """回傳指定學號的 Authorization header（A/B/C/admin 或示範學生 D、E）。"""
    alias = {"A": "113000001", "B": "113000002", "C": "113000003", "admin": "admin001",
             "D": "110900050", "E": "110900051", "F": "110900052"}
    cache = {}

    def get(name):
        if name not in cache:
            uid = conn.execute("SELECT user_id FROM users WHERE student_no = ?", (alias[name],)).fetchone()[0]
            tok = new_token()
            far = clock.iso(clock.now() + timedelta(days=365))
            conn.execute("INSERT INTO auth_token(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                         (hash_token(tok), uid, clock.iso(clock.now()), far))
            cache[name] = {"Authorization": f"Bearer {tok}"}
        return cache[name]
    return get


def uid_of(conn, student_no):
    return conn.execute("SELECT user_id FROM users WHERE student_no = ?", (student_no,)).fetchone()[0]


@pytest.fixture
def make_group(client, who, lib):
    def create(by="A", **kw):
        body = {
            "group_name": "115-2 統計學期末考讀書團",
            "library_id": lib("daxian"),
            "activity_date": day(),
            "start_time": "14:00",
            "end_time": "17:00",
            "min_members": 3,
            "max_members": 6,
            "description": "一起準備統計學期末考，互相討論題目。",
            "recruitment_deadline": f"{day(9)}T22:00:00+08:00",
        }
        body.update(kw)
        return client.post("/api/groups", json=body, headers=who(by))
    return create


def join(client, h, gid):
    return client.post(f"/api/groups/{gid}/join", json={}, headers=h)


def notes(client, h, ntype=None):
    items = client.get("/api/me/notifications", headers=h).json()["items"]
    return [n for n in items if ntype is None or n["type"] == ntype]


def chats(conn, gid):
    return conn.execute("SELECT COUNT(*) FROM group_chat WHERE group_id = ?", (gid,)).fetchone()[0]


# ---------------------------------------------------------------- 討論室資訊

def test_rooms_are_labelled_as_mock_data(client, who, lib):
    res = client.get("/api/discussion/rooms", headers=who("A"))
    assert res.status_code == 200
    data = res.json()
    assert data["data_source"] == "mock" and data["is_live"] is False
    libs = {r["library_name"] for r in data["rooms"]}
    assert libs == {"中正圖書館", "達賢圖書館", "商學院圖書館", "綜院圖書館"}
    r = data["rooms"][0]
    for key in ("room_no", "room_name", "capacity", "min_people", "date", "free_ranges", "booking_status",
                "open_for_group"):
        assert key in r

    meta = client.get("/api/discussion/meta", headers=who("A")).json()
    assert meta["is_live"] is False and len(meta["libraries"]) == 4


def test_room_filters(client, who, lib, make_group):
    h = who("A")
    only_dx = client.get(f"/api/discussion/rooms?library_id={lib('daxian')}&date={day()}", headers=h).json()["rooms"]
    assert only_dx and all(r["library_name"] == "達賢圖書館" for r in only_dx)
    big = client.get("/api/discussion/rooms?min_capacity=10", headers=h).json()["rooms"]
    assert big and all(r["capacity"] >= 10 for r in big)
    # 第 10 天沒有任何預約：全部時段可預約
    free = client.get(f"/api/discussion/rooms?date={day()}&start=14:00&end=16:00", headers=h).json()["rooms"]
    assert all(r["slot_available"] for r in free)
    # 發起揪團後，該討論室此時段變成不可預約，並顯示「開放揪團」
    g = make_group().json()
    rooms = client.get(f"/api/discussion/rooms?date={day()}&start=15:00&end=16:00", headers=h).json()["rooms"]
    mine = next(r for r in rooms if r["room_id"] == g["room"]["room_id"])
    assert mine["slot_available"] is False and mine["open_for_group"] is True
    assert mine["open_groups"][0]["group_id"] == g["group_id"]
    # 只選開始時間 / 日期超出範圍 → 422
    assert client.get("/api/discussion/rooms?start=14:00", headers=h).status_code == 422
    assert client.get(f"/api/discussion/rooms?date={day(30)}", headers=h).status_code == 422


# ---------------------------------------------------------------- T1 發起揪團

def test_T1_create_group(client, who, conn, make_group):
    res = make_group()
    assert res.status_code == 201, res.text
    g = res.json()
    assert g["status"] == "recruiting" and g["status_label"] == "招募中"
    assert g["member_count"] == 1                                  # 發起人自動成為第一位團員
    assert g["me"]["is_member"] and g["me"]["is_organizer"] and g["me"]["can_cancel"]
    assert g["members"][0]["member_role"] == "organizer"
    assert g["library_name"] == "達賢圖書館" and g["room"]["capacity"] >= 6   # 系統推薦容量足夠的討論室
    assert g["venue"]["status"] == "none"                         # 未成團不會申請場地
    assert g["has_chat"] is False and chats(conn, g["group_id"]) == 0

    lobby = client.get("/api/groups", headers=who("B")).json()["items"]
    card = next(x for x in lobby if x["group_id"] == g["group_id"])
    assert card["organizer"]["name"] == "測試學生 A" and card["me"]["can_join"]
    assert card["member_count"] == 1 and card["min_members"] == 3 and card["max_members"] == 6


def test_T1b_create_validation(client, who, make_group, room):
    assert make_group(min_members=5, max_members=3).json()["error"]["code"] == "INVALID_MEMBERS"
    assert make_group(min_members=1).json()["error"]["code"] == "INVALID_MEMBERS"
    assert make_group(recruitment_deadline=f"{day(10)}T15:00:00+08:00").json()["error"]["code"] == "INVALID_DEADLINE"
    assert make_group(start_time="07:00").json()["error"]["code"] == "OUTSIDE_OPEN_HOURS"
    assert make_group(start_time="14:15").json()["error"]["code"] == "INVALID_TIME"
    assert make_group(end_time="19:00").json()["error"]["code"] == "INVALID_DURATION"   # 超過 4 小時
    assert make_group(activity_date=day(-1)).json()["error"]["code"] == "DATE_IN_PAST"
    assert make_group(room_id=room("DX-501")).json()["error"]["code"] == "ROOM_TOO_SMALL"   # 1–4 人房 < 6
    assert make_group(room_id=room("ZZ-B")).json()["error"]["code"] == "ROOM_LIBRARY_MISMATCH"
    assert make_group(group_name="   ").json()["error"]["code"] == "INVALID_NAME"
    res = make_group(by="admin")
    assert res.status_code == 403 and res.json()["error"]["code"] == "STUDENT_ONLY"
    # 指定場地
    g = make_group(room_id=room("DX-404")).json()
    assert g["room"]["room_no"] == "DX-404" and g["room"]["min_people"] == 3


# ---------------------------------------------------------------- T2 / T3 加入

def test_T2_other_user_joins(client, who, make_group):
    gid = make_group().json()["group_id"]
    res = join(client, who("B"), gid)
    assert res.status_code == 200, res.text
    g = res.json()
    assert g["member_count"] == 2 and g["me"]["is_member"] and g["status"] == "recruiting"
    assert g["formed_now"] is False
    n = notes(client, who("A"), "group_joined")
    assert n and "測試學生 B" in n[0]["body"] and "115-2 統計學期末考讀書團" in n[0]["title"]
    assert n[0]["link"] == f"#/groups/{gid}"


def test_T3_cannot_join_twice(client, who, conn, make_group):
    gid = make_group().json()["group_id"]
    assert join(client, who("B"), gid).status_code == 200
    res = join(client, who("B"), gid)
    assert res.status_code == 409 and res.json()["error"]["code"] == "ALREADY_JOINED"
    res = join(client, who("A"), gid)       # 發起人本來就是團員
    assert res.json()["error"]["code"] == "ALREADY_JOINED"
    assert client.get(f"/api/groups/{gid}", headers=who("A")).json()["member_count"] == 2
    # 資料庫層：UNIQUE (group_id, user_id)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO group_member(group_id, user_id, joined_at) VALUES (?, ?, ?)",
                     (gid, uid_of(conn, "113000002"), clock.iso(clock.now())))


# ---------------------------------------------------------------- T4 自動成團

def test_T4_reaching_min_forms_group_and_chat(client, who, conn, make_group):
    gid = make_group().json()["group_id"]
    join(client, who("B"), gid)
    assert chats(conn, gid) == 0
    res = join(client, who("C"), gid)
    g = res.json()
    assert g["formed_now"] is True
    assert g["status"] == "formed" and g["status_label"] == "已成團"
    assert g["recruitment_open"] is False                          # 成團即停止招募
    assert g["has_chat"] and chats(conn, gid) == 1
    assert [m["name"] for m in g["members"]] == ["測試學生 A", "測試學生 B", "測試學生 C"]
    # 成員名單附學號（信箱 @ 前面），但不外流信箱
    assert [m["student_id"] for m in g["members"]] == ["113000001", "113000002", "113000003"]
    assert all("email" not in m and "student_no" not in m for m in g["members"])
    # 成團 ≠ 預約成功
    assert g["venue"]["status"] == "pending" and g["venue"]["label"] == "已成團，待確認場地預約"
    b = conn.execute("SELECT * FROM room_booking WHERE group_id = ?", (gid,)).fetchone()
    assert b["booking_status"] == "pending" and b["source"] == "group"
    for name in ("A", "B", "C"):
        n = notes(client, who(name), "group_formed")
        assert n and "成團不代表討論室已預約成功" in n[0]["body"]
    # 群組名稱沿用揪團名稱
    assert client.get(f"/api/groups/{gid}", headers=who("C")).json()["group_name"] == "115-2 統計學期末考讀書團"
    # 成團後停止招募：第 4 人不能加入，也看不到聊天室
    assert join(client, who("D"), gid).json()["error"]["code"] == "GROUP_FORMED"
    assert chats(conn, gid) == 1
    assert client.get(f"/api/groups/{gid}/messages", headers=who("D")).status_code == 403


def test_T4b_database_guards_formation(client, who, conn, make_group):
    gid = make_group().json()["group_id"]
    join(client, who("B"), gid)
    with pytest.raises(sqlite3.IntegrityError, match="BELOW_MIN_MEMBERS"):
        conn.execute("UPDATE group_invitation SET status = 'formed', formed_at = ? WHERE group_id = ?",
                     (clock.iso(clock.now()), gid))
    with pytest.raises(sqlite3.IntegrityError, match="GROUP_NOT_FORMED"):
        conn.execute("INSERT INTO group_chat(group_id, created_at) VALUES (?, ?)", (gid, clock.iso(clock.now())))
    join(client, who("C"), gid)
    with pytest.raises(sqlite3.IntegrityError):     # 每個揪團只能有一個群組
        conn.execute("INSERT INTO group_chat(group_id, created_at) VALUES (?, ?)", (gid, clock.iso(clock.now())))
    with pytest.raises(sqlite3.IntegrityError, match="INVALID_GROUP_STATUS"):
        conn.execute("UPDATE group_invitation SET status = 'recruiting' WHERE group_id = ?", (gid,))


# ---------------------------------------------------------------- T5 未達最低人數

def test_T5_not_enough_members_no_group(client, who, conn, make_group):
    gid = make_group().json()["group_id"]
    join(client, who("B"), gid)
    res = client.get(f"/api/groups/{gid}/messages", headers=who("A"))
    assert res.status_code == 409 and res.json()["error"]["code"] == "GROUP_NOT_FORMED"
    assert chats(conn, gid) == 0

    advance_to(day(9), "23:00")          # 超過招募截止（第 9 天 22:00），活動尚未開始
    result = group_sweep_once()          # 背景排程，不經過任何 API
    assert result["failed"] >= 1         # （seed 中招募中的揪團也一併截止）
    g = client.get(f"/api/groups/{gid}", headers=who("A")).json()
    assert g["status"] == "failed" and g["status_label"] == "未成團"
    assert chats(conn, gid) == 0
    assert conn.execute("SELECT COUNT(*) FROM room_booking WHERE group_id = ?", (gid,)).fetchone()[0] == 0
    for name in ("A", "B"):
        n = notes(client, who(name), "group_failed")
        assert n and "未達最低成團人數 3 人" in n[0]["body"]
    assert group_sweep_once()["failed"] == 0      # 不會重複處理


# ---------------------------------------------------------------- T6 成團即停止招募／人數上限

def test_T6_formed_group_stops_recruiting(client, who, conn, make_group):
    gid = make_group(min_members=2, max_members=4).json()["group_id"]     # 系統推薦 1–4 人的 501／701
    assert join(client, who("B"), gid).json()["status"] == "formed"
    # 仍有名額（2 / 4），但已成團 → 不能再加入
    res = join(client, who("C"), gid)
    assert res.status_code == 409 and res.json()["error"]["code"] == "GROUP_FORMED"
    c_view = client.get(f"/api/groups/{gid}", headers=who("C")).json()
    assert c_view["me"]["can_join"] is False and c_view["me"]["join_block_reason"] == "此揪團已成團，已停止招募"
    assert c_view["recruitment_open"] is False and c_view["member_count"] == 2
    # 從揪團大廳消失，但成員在「我的揪團」查得到
    assert gid not in [x["group_id"] for x in client.get("/api/groups", headers=who("C")).json()["items"]]
    for name in ("A", "B"):
        assert gid in [x["group_id"] for x in client.get("/api/groups/mine", headers=who(name)).json()["items"]]
    # 資料庫層：已成團的揪團不能新增成員
    with pytest.raises(sqlite3.IntegrityError, match="GROUP_CLOSED"):
        conn.execute("INSERT INTO group_member(group_id, user_id, joined_at) VALUES (?, ?, ?)",
                     (gid, uid_of(conn, "113000003"), clock.iso(clock.now())))


def test_T6b_member_limit_trigger(client, who, conn, make_group):
    """資料庫層最後防線：即使繞過後端直接寫入，也不能超過最高人數。"""
    gid = make_group(min_members=3, max_members=3).json()["group_id"]
    now = clock.iso(clock.now())
    for no in ("113000002", "113000003"):     # 直接寫入（不經後端，所以狀態仍為招募中）
        conn.execute("INSERT INTO group_member(group_id, user_id, joined_at) VALUES (?, ?, ?)",
                     (gid, uid_of(conn, no), now))
    with pytest.raises(sqlite3.IntegrityError, match="GROUP_FULL"):
        conn.execute("INSERT INTO group_member(group_id, user_id, joined_at) VALUES (?, ?, ?)",
                     (gid, uid_of(conn, "110900050"), now))


# ---------------------------------------------------------------- T7 招募截止

def test_T7_cannot_join_after_deadline(client, who, make_group):
    formed = make_group(min_members=2, max_members=4).json()["group_id"]
    join(client, who("B"), formed)
    recruiting = make_group(by="C", start_time="18:00", end_time="20:00").json()["group_id"]

    advance_to(day(9), "23:00")
    res = join(client, who("D"), formed)
    assert res.status_code == 409 and res.json()["error"]["code"] == "GROUP_FORMED"
    assert client.get(f"/api/groups/{formed}", headers=who("D")).json()["status_label"] == "已成團"
    # 招募中但已截止：加入前先執行排程判定為未成團（不需要等背景排程）
    res = join(client, who("D"), recruiting)
    assert res.status_code == 409 and res.json()["error"]["code"] == "GROUP_FAILED"


# ---------------------------------------------------------------- T8 / T9 聊天

@pytest.fixture
def formed_group(client, who, make_group):
    gid = make_group(min_members=2, max_members=4).json()["group_id"]
    assert join(client, who("B"), gid).json()["status"] == "formed"
    return gid


def test_T8_members_can_chat(client, who, formed_group):
    gid = formed_group
    r1 = client.post(f"/api/groups/{gid}/messages", json={"content": "大家好，我帶考古題！"}, headers=who("A"))
    assert r1.status_code == 201
    r2 = client.post(f"/api/groups/{gid}/messages", json={"content": "  收到 👍  "}, headers=who("B"))
    assert r2.json()["content"] == "收到 👍"
    data = client.get(f"/api/groups/{gid}/messages", headers=who("B")).json()
    assert [(m["sender_name"], m["content"], m["is_mine"]) for m in data["items"]] == [
        ("測試學生 A", "大家好，我帶考古題！", False), ("測試學生 B", "收到 👍", True)]
    assert all(m["sent_at"] for m in data["items"])
    # 增量讀取
    after = client.get(f"/api/groups/{gid}/messages?after_id={data['items'][0]['message_id']}", headers=who("A")).json()
    assert [m["content"] for m in after["items"]] == ["收到 👍"]
    assert client.post(f"/api/groups/{gid}/messages", json={"content": "   "}, headers=who("A")).status_code == 422
    assert client.post(f"/api/groups/{gid}/messages", json={"content": "x" * 1001}, headers=who("A")).status_code == 422


def test_T9_chat_persists_after_reload_and_relogin(client, who, conn, formed_group, fresh_db):
    gid = formed_group
    client.post(f"/api/groups/{gid}/messages", json={"content": "明天見"}, headers=who("A"))
    # 重新登入（新的權杖）＋新的連線（模擬重新整理）
    res = client.post("/api/auth/login", json={"student_no": "113000002", "password": "nccu1234"})
    client.cookies.clear()
    h = {"Authorization": f"Bearer {res.json()['token']}"}
    items = client.get(f"/api/groups/{gid}/messages", headers=h).json()["items"]
    assert [m["content"] for m in items] == ["明天見"]
    from app import db
    other = db.connect(fresh_db)
    try:
        assert other.execute("SELECT content FROM chat_message m JOIN group_chat c ON c.chat_id = m.chat_id "
                             "WHERE c.group_id = ?", (gid,)).fetchone()[0] == "明天見"
    finally:
        other.close()


# ---------------------------------------------------------------- 揪團大廳只顯示招募中

def test_lobby_only_shows_recruiting(client, who, make_group):
    lobby_ids = lambda: [x["group_id"] for x in client.get("/api/groups", headers=who("D")).json()["items"]]
    recruiting = make_group().json()["group_id"]
    formed = make_group(by="C", min_members=2, max_members=4, start_time="09:00", end_time="11:00").json()["group_id"]
    assert recruiting in lobby_ids() and formed in lobby_ids()
    join(client, who("B"), formed)                       # 達最低人數 → 已成團，從大廳消失
    assert formed not in lobby_ids() and recruiting in lobby_ids()
    items = client.get("/api/groups", headers=who("D")).json()["items"]
    assert all(x["status"] == "recruiting" and x["recruitment_open"] for x in items)
    assert client.get(f"/api/groups/{formed}", headers=who("D")).status_code == 200   # 仍可用連結查看
    advance_to(day(9), "23:00")                          # 招募截止 → 也從大廳消失
    assert lobby_ids() == []


# ---------------------------------------------------------------- T10 歷史紀錄

def test_T10_history_kept_after_activity_ends(client, who, formed_group):
    gid = formed_group
    client.post(f"/api/groups/{gid}/messages", json={"content": "活動前的訊息"}, headers=who("A"))
    clock.advance(days=11)
    g = client.get(f"/api/groups/{gid}", headers=who("A")).json()
    assert g["phase"] == "ended" and g["status_label"] == "活動已結束" and g["status"] == "formed"
    assert [m["content"] for m in client.get(f"/api/groups/{gid}/messages", headers=who("B")).json()["items"]] \
        == ["活動前的訊息"]
    mine = client.get("/api/groups/mine", headers=who("B")).json()["items"]
    assert any(x["group_id"] == gid and x["phase"] == "ended" for x in mine)
    open_ids = [x["group_id"] for x in client.get("/api/groups", headers=who("C")).json()["items"]]
    assert gid not in open_ids
    # seed 中已結束的活動（A 發起、B/C 參加）也可以查看聊天紀錄
    past = next(x for x in client.get("/api/groups/mine", headers=who("C")).json()["items"]
                if x["group_name"] == "微積分期中考衝刺")
    assert past["phase"] == "ended"
    assert len(client.get(f"/api/groups/{past['group_id']}/messages", headers=who("C")).json()["items"]) == 5


# ---------------------------------------------------------------- T11 預約衝突

def test_T11_room_double_booking_blocked(client, who, conn, make_group, room):
    dx4 = room("DX-404")
    g = make_group(room_id=dx4).json()
    res = make_group(by="C", room_id=dx4, start_time="16:00", end_time="18:00")
    assert res.status_code == 409 and res.json()["error"]["code"] == "ROOM_TIME_CONFLICT"
    # 相鄰（不重疊）時段可以
    assert make_group(by="C", room_id=dx4, start_time="17:00", end_time="19:00").status_code == 201
    # 不指定場地：系統推薦其他空閒討論室
    other = make_group(by="D", start_time="15:00", end_time="16:00").json()
    assert other["room"]["room_id"] != dx4 and other["library_name"] == "達賢圖書館"

    # 資料庫層：同一討論室、相同日期、重疊時段的有效預約被擋下
    a = uid_of(conn, "113000001")
    now = clock.iso(clock.now())
    ins = ("INSERT INTO room_booking(room_id, organizer_id, booking_date, start_time, end_time, booking_status, "
           "source, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'mock_external', ?, ?)")
    conn.execute(ins, (dx4, a, day(11), "10:00", "12:00", "confirmed", now, now))
    with pytest.raises(sqlite3.IntegrityError, match="ROOM_DOUBLE_BOOKED"):
        conn.execute(ins, (dx4, a, day(11), "11:30", "13:00", "pending", now, now))
    conn.execute(ins, (dx4, a, day(11), "12:00", "13:00", "pending", now, now))     # 相鄰可以
    conn.execute(ins, (dx4, a, day(11), "10:00", "12:00", "failed", now, now))      # 失敗的不算有效預約
    # 資料庫層：揪團與既有預約重疊
    with pytest.raises(sqlite3.IntegrityError, match="ROOM_TIME_CONFLICT"):
        conn.execute(
            "INSERT INTO group_invitation(organizer_id, group_name, library_id, room_id, activity_date, start_time, "
            "end_time, starts_at, ends_at, min_members, max_members, recruitment_deadline, created_at) "
            "SELECT ?, 'x', library_id, room_id, ?, '11:00', '12:00', ?, ?, 3, 4, ?, ? FROM discussion_room "
            "WHERE room_id = ?", (a, day(11), now, now, now, now, dx4))
    assert g["group_id"]


def test_T11b_formation_rechecks_room(client, who, conn, make_group):
    """招募期間學校系統的場地被別人預約了：成團時確認失敗，不假裝預約成功。"""
    g = make_group(min_members=2, max_members=4).json()
    now = clock.iso(clock.now())
    # 模擬外部系統直接寫入（繞過揪團檢查），與招募中的揪團時段重疊
    conn.execute("INSERT INTO room_booking(room_id, organizer_id, booking_date, start_time, end_time, booking_status, "
                 "source, created_at, updated_at) VALUES (?, ?, ?, '15:00', '16:00', 'confirmed', 'mock_external', ?, ?)",
                 (g["room"]["room_id"], uid_of(conn, "110900099"), day(), now, now))
    res = join(client, who("B"), g["group_id"]).json()
    assert res["status"] == "formed" and res["venue"]["status"] == "failed"
    assert notes(client, who("A"), "booking_failed")


# ---------------------------------------------------------------- T12 權限

def test_T12_permissions(client, who, formed_group, make_group):
    gid = formed_group
    # 非成員：看不到成員名單、不能讀寫聊天室
    d = client.get(f"/api/groups/{gid}", headers=who("D")).json()
    assert d["members"] is None and d["me"]["is_member"] is False and d["me"]["can_chat"] is False
    for res in (client.get(f"/api/groups/{gid}/messages", headers=who("D")),
                client.post(f"/api/groups/{gid}/messages", json={"content": "hi"}, headers=who("D"))):
        assert res.status_code == 403 and res.json()["error"]["code"] == "NOT_MEMBER"
    # 館員也不能讀聊天內容、不能加入
    assert client.get(f"/api/groups/{gid}/messages", headers=who("admin")).status_code == 403
    assert join(client, who("admin"), gid).json()["error"]["code"] == "STUDENT_ONLY"
    # 只有發起人可以取消
    res = client.post(f"/api/groups/{gid}/cancel", json={}, headers=who("B"))
    assert res.status_code == 403 and res.json()["error"]["code"] == "NOT_ORGANIZER"
    # 學生不能使用館員的場地確認 API
    assert client.get("/api/discussion/bookings", headers=who("B")).status_code == 403
    # 「我的揪團」只包含自己的
    assert all(x["me"]["is_member"] for x in client.get("/api/groups/mine", headers=who("D")).json()["items"])
    assert gid not in [x["group_id"] for x in client.get("/api/groups/mine", headers=who("D")).json()["items"]]


@pytest.mark.parametrize("method,path", [
    ("get", "/api/discussion/meta"), ("get", "/api/discussion/rooms"), ("get", "/api/groups"),
    ("get", "/api/groups/mine"), ("post", "/api/groups"), ("get", "/api/groups/1"),
    ("post", "/api/groups/1/join"), ("post", "/api/groups/1/leave"), ("post", "/api/groups/1/cancel"),
    ("get", "/api/groups/1/messages"), ("post", "/api/groups/1/messages"), ("get", "/api/discussion/bookings"),
])
def test_T12b_unauthenticated(client, method, path):
    res = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
    assert res.status_code == 401 and res.json()["error"]["code"] == "UNAUTHORIZED"


# ---------------------------------------------------------------- 其他規則

def test_leave_and_rejoin_before_formation(client, who, make_group):
    gid = make_group().json()["group_id"]
    join(client, who("B"), gid)
    assert client.post(f"/api/groups/{gid}/leave", json={}, headers=who("B")).json()["member_count"] == 1
    assert notes(client, who("A"), "group_left")
    res = client.post(f"/api/groups/{gid}/leave", json={}, headers=who("A"))
    assert res.json()["error"]["code"] == "ORGANIZER_CANNOT_LEAVE"
    assert join(client, who("B"), gid).json()["member_count"] == 2          # 可以重新加入（同一筆紀錄）
    join(client, who("C"), gid)
    res = client.post(f"/api/groups/{gid}/leave", json={}, headers=who("B"))
    assert res.json()["error"]["code"] == "CANNOT_LEAVE"                    # 成團後不能退出


def test_cancel_keeps_history_and_releases_room(client, who, conn, formed_group, make_group):
    gid = formed_group
    client.post(f"/api/groups/{gid}/messages", json={"content": "取消前"}, headers=who("B"))
    g = client.post(f"/api/groups/{gid}/cancel", json={}, headers=who("A")).json()
    assert g["status"] == "cancelled" and g["venue"]["status"] == "cancelled"
    assert notes(client, who("B"), "group_cancelled")
    data = client.get(f"/api/groups/{gid}/messages", headers=who("B")).json()
    assert [m["content"] for m in data["items"]] == ["取消前"] and data["can_send"] is False
    res = client.post(f"/api/groups/{gid}/messages", json={"content": "x"}, headers=who("B"))
    assert res.json()["error"]["code"] == "CHAT_READ_ONLY"
    assert join(client, who("D"), gid).json()["error"]["code"] == "GROUP_CANCELLED"
    # 場地釋出：同一討論室同一時段可以再發起
    assert make_group(by="C", room_id=g["room"]["room_id"], max_members=4).status_code == 201


def test_admin_confirms_or_rejects_booking(client, who, conn, formed_group, make_group):
    items = client.get("/api/discussion/bookings?status=pending", headers=who("admin")).json()["items"]
    b = next(x for x in items if x["group_id"] == formed_group)
    res = client.post(f"/api/discussion/bookings/{b['booking_id']}/review",
                      json={"action": "confirm", "external_ref": "NCCU-123"}, headers=who("admin"))
    assert res.status_code == 200
    g = client.get(f"/api/groups/{formed_group}", headers=who("B")).json()
    assert g["venue"]["status"] == "confirmed" and g["venue"]["external_ref"] == "NCCU-123"
    assert notes(client, who("B"), "booking_confirmed")
    again = client.post(f"/api/discussion/bookings/{b['booking_id']}/review", json={"action": "reject"},
                        headers=who("admin"))
    assert again.json()["error"]["code"] == "BOOKING_NOT_PENDING"

    g2 = make_group(by="C", min_members=2, max_members=4, start_time="18:00", end_time="20:00").json()["group_id"]
    join(client, who("D"), g2)
    b2 = next(x for x in client.get("/api/discussion/bookings", headers=who("admin")).json()["items"]
              if x["group_id"] == g2)
    client.post(f"/api/discussion/bookings/{b2['booking_id']}/review", json={"action": "reject", "note": "設備維修"},
                headers=who("admin"))
    assert client.get(f"/api/groups/{g2}", headers=who("C")).json()["venue"]["status"] == "failed"
    n = notes(client, who("D"), "booking_failed")
    assert n and "設備維修" in n[0]["body"]


def test_reminders_sent_once(client, who, make_group):
    g = make_group(min_members=2, max_members=4).json()["group_id"]          # 截止：第 9 天 22:00；活動：第 10 天 14:00
    pending = make_group(by="C", start_time="18:00", end_time="20:00").json()["group_id"]
    join(client, who("B"), g)
    d9, d10 = day(9), day(10)
    advance_to(d9, "21:30")
    assert group_sweep_once()["deadline_reminded"] == 1        # 只有招募中的揪團需要提醒
    n = notes(client, who("C"), "group_deadline_soon")
    assert n and "還差 2 人成團" in n[0]["body"]
    assert group_sweep_once()["deadline_reminded"] == 0
    advance_to(d10, "13:15")
    assert group_sweep_once()["activity_reminded"] == 1
    assert notes(client, who("B"), "group_activity_soon")
    assert group_sweep_once()["activity_reminded"] == 0
    assert client.get(f"/api/groups/{pending}", headers=who("C")).json()["status"] == "failed"


def test_schedule_conflict_for_same_user(client, who, make_group, lib):
    make_group()
    res = make_group(library_id=lib("zhongzheng"), start_time="16:00", end_time="18:00")
    assert res.status_code == 409 and res.json()["error"]["code"] == "SCHEDULE_CONFLICT"


def test_recommend_room(client, who, lib):
    res = client.get(f"/api/discussion/recommend?library_id={lib('zhongzheng')}&date={day()}"
                     f"&start=14:00&end=16:00&max_members=7", headers=who("A")).json()
    assert res["room"]["capacity"] >= 7 and res["room"]["room_no"] == "ZZ-A"   # 容量足夠中最小的（5–10 人）
    # 最低成團 3 人：集思小間 A 最低需 5 人，B～D 只容納 6 人 → 沒有符合規定的討論室
    res = client.get(f"/api/discussion/recommend?library_id={lib('zhongzheng')}&date={day()}"
                     f"&start=14:00&end=16:00&max_members=7&min_members=3", headers=who("A")).json()
    assert res["room"] is None and "人數規定" in res["message"]


# ---------------------------------------------------------------- 學校規定的最低報到人數

def test_room_min_people_follows_library_rules(client, who, conn):
    """各討論室的人數範圍依「討論空間借用要點」（111.10.21 修訂）第二點。"""
    rows = {r["room_no"]: (r["min_people"], r["capacity"])
            for r in client.get(f"/api/discussion/rooms?date={day()}", headers=who("A")).json()["rooms"]}
    assert rows["ZZ-A"] == (5, 10) and rows["ZZ-B"] == (3, 6)
    assert rows["CM-1"] == (3, 8) and rows["CM-2"] == (3, 12) and rows["SS-1"] == (3, 12)
    assert rows["DX-501"] == (1, 4) and rows["DX-404"] == (3, 9)
    assert rows["DX-510"] == (5, 15) and rows["DX-814"] == (5, 24)
    assert len(rows) == 28          # 中正 4、商圖 2、綜圖 1、達賢 21


def test_min_members_cannot_be_below_room_minimum(client, who, conn, make_group, room, lib):
    # 指定討論室：最低成團人數低於該室最低報到人數 → 422
    res = make_group(room_id=room("DX-814"), min_members=3, max_members=10)
    assert res.status_code == 422 and res.json()["error"]["code"] == "ROOM_MIN_PEOPLE"
    assert "5" in res.json()["error"]["message"]
    res = make_group(room_id=room("DX-404"), min_members=2, max_members=6)
    assert res.json()["error"]["code"] == "ROOM_MIN_PEOPLE"
    # 等於最低報到人數即可
    g = make_group(room_id=room("DX-814"), min_members=5, max_members=10).json()
    assert g["room"]["room_no"] == "DX-814" and g["min_members"] == 5
    # 系統推薦：只會挑最低報到人數 <= 最低成團人數的討論室
    g = make_group(by="C", min_members=2, max_members=4, start_time="09:00", end_time="11:00").json()
    assert g["room"]["min_people"] <= 2 and g["room"]["room_no"] in ("DX-501", "DX-701")
    res = make_group(by="D", library_id=lib("zhongzheng"), min_members=2, max_members=4)
    assert res.status_code == 409 and res.json()["error"]["code"] == "NO_ROOM_AVAILABLE"
    # 資料庫層：觸發器擋下低於最低報到人數的揪團
    a = uid_of(conn, "113000001")
    now = clock.iso(clock.now())
    with pytest.raises(sqlite3.IntegrityError, match="ROOM_MIN_PEOPLE"):
        conn.execute(
            "INSERT INTO group_invitation(organizer_id, group_name, library_id, room_id, activity_date, start_time, "
            "end_time, starts_at, ends_at, min_members, max_members, recruitment_deadline, created_at) "
            "SELECT ?, 'x', library_id, room_id, ?, '08:00', '09:00', ?, ?, 4, 10, ?, ? FROM discussion_room "
            "WHERE room_id = ?", (a, day(11), now, now, now, now, room("DX-814")))


def test_seat_features_unaffected(client, who, free_seat):
    """揪團與座位互不影響：有揪團的同學仍可正常入座、暫離、離座。"""
    h = who("A")
    sid = client.post("/api/sessions", json={"qr_token": seat_qr(free_seat())}, headers=h).json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/away", headers=h).status_code == 200
    assert client.post(f"/api/sessions/{sid}/leave", headers=h).status_code == 200


def test_concurrent_join_last_spot(client, who, make_group):
    """兩人同時搶最後一個名額（加入即成團）：重複 5 次，每次恰好一人成功，另一人因已成團被擋下。"""
    for i in range(5):
        start = 8 + i * 2
        gid = make_group(min_members=3, max_members=3, activity_date=day(12),
                         start_time=f"{start:02d}:00", end_time=f"{start + 1:02d}:00",
                         recruitment_deadline=f"{day(11)}T22:00:00+08:00").json()["group_id"]
        assert join(client, who("C"), gid).json()["status"] == "recruiting"
        heads = [who("D"), who("E")]
        results = [None, None]
        barrier = threading.Barrier(2)

        def go(k):
            barrier.wait()
            results[k] = join(client, heads[k], gid)

        threads = [threading.Thread(target=go, args=(k,)) for k in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
        assert {r.json().get("error", {}).get("code") for r in results} == {None, "GROUP_FORMED"}
        assert client.get(f"/api/groups/{gid}", headers=who("C")).json()["member_count"] == 3


def test_member_student_id_comes_from_email(client, who, conn, make_group):
    gid = make_group().json()["group_id"]
    conn.execute("UPDATE users SET email = '113999888@g.nccu.edu.tw' WHERE student_no = '113000001'")
    conn.commit()
    g = client.get(f"/api/groups/{gid}", headers=who("A")).json()
    assert g["members"][0]["student_id"] == "113999888"
    assert all("email" not in m for m in g["member_history"])
