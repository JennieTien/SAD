"""驗收測試 T1–T10（對應企畫書第十五章）以及其他核心規則測試。"""
import sqlite3
import threading

import pytest

from app import clock, config
from app.main import sweep_once
from conftest import seat_qr


# ---------------------------------------------------------------- helpers

def sit(client, h, seat_id, confirm=False):
    return client.post("/api/sessions", json={"qr_token": seat_qr(seat_id), "confirm_switch": confirm}, headers=h)


def me(client, h):
    res = client.get("/api/me", headers=h)
    assert res.status_code == 200, res.text
    return res.json()


def active_sessions(conn, user_student_no):
    return conn.execute(
        "SELECT ss.* FROM seat_session ss JOIN users u ON u.user_id = ss.user_id "
        "WHERE u.student_no = ? AND ss.status <> 'ended'", (user_student_no,)).fetchall()


def overdue_away_session(client, users, free_seat, who="A", minutes=None):
    """讓某位學生入座→暫離→時間經過 minutes 分鐘，回傳 session_id。"""
    res = sit(client, users[who], free_seat())
    assert res.status_code == 201, res.text
    sid = res.json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/away", headers=users[who]).status_code == 200
    clock.advance(minutes=config.AWAY_LIMIT_MINUTES + 1 if minutes is None else minutes)
    return sid


def report(client, h, sid):
    return client.post("/api/reports", json={"session_id": sid}, headers=h)


def reported_session(client, users, free_seat):
    """A 暫離超時 → B 檢舉（通知館員），回傳 (session_id, report_id)。"""
    sid = overdue_away_session(client, users, free_seat)
    res = report(client, users["B"], sid)
    assert res.status_code == 201, res.text
    return sid, res.json()["report_id"]


def review(client, users, rid, action, note=None):
    return client.post(f"/api/admin/reports/{rid}/review", json={"action": action, "note": note},
                       headers=users["admin"])


# ---------------------------------------------------------------- T1 一人一席

def test_T1_one_user_one_seat(client, users, conn, seat_of):
    zz5, dx3 = seat_of("zhongzheng", 5), seat_of("daxian", 3)
    res = sit(client, users["A"], zz5)
    assert res.status_code == 201

    res = sit(client, users["A"], dx3)
    assert res.status_code == 409
    err = res.json()["error"]
    assert err["code"] == "SWITCH_REQUIRED"
    assert "中正圖書館 5 號座位" in err["message"] and "達賢圖書館 3 號座位" in err["message"]
    assert err["current_seat"]["seat_id"] == zz5
    assert len(active_sessions(conn, "113000001")) == 1   # 未確認前不變

    res = sit(client, users["A"], dx3, confirm=True)
    assert res.status_code == 201
    assert res.json()["switched_from"] == {"library_name": "中正圖書館", "seat_no": "5"}

    rows = active_sessions(conn, "113000001")
    assert len(rows) == 1 and rows[0]["seat_id"] == dx3
    zz_lib = conn.execute("SELECT library_id FROM seat WHERE seat_id = ?", (zz5,)).fetchone()[0]
    seats = client.get(f"/api/libraries/{zz_lib}/seats", headers=users["A"]).json()["seats"]
    assert next(s for s in seats if s["seat_id"] == zz5)["status"] == "available"
    assert me(client, users["A"])["current_seat"]["seat_id"] == dx3


def test_T1b_switch_rolls_back_when_target_taken(client, users, conn, seat_of, free_seat):
    a_seat, target = free_seat(), free_seat("daxian")
    assert sit(client, users["A"], a_seat).status_code == 201
    assert sit(client, users["B"], target).status_code == 201
    res = sit(client, users["A"], target, confirm=True)
    assert res.status_code == 409 and res.json()["error"]["code"] == "SEAT_TAKEN"
    rows = active_sessions(conn, "113000001")
    assert len(rows) == 1 and rows[0]["seat_id"] == a_seat   # 原座位保留


def test_T1c_database_enforces_one_active_session(conn, free_seat):
    uid = conn.execute("SELECT user_id FROM users WHERE student_no = '113000001'").fetchone()[0]
    now = clock.iso(clock.now())
    conn.execute("INSERT INTO seat_session(user_id, seat_id, status, started_at) VALUES (?, ?, 'occupied', ?)",
                 (uid, free_seat(), now))
    with pytest.raises(sqlite3.IntegrityError):   # 同一使用者第二筆有效 session
        conn.execute("INSERT INTO seat_session(user_id, seat_id, status, started_at) VALUES (?, ?, 'occupied', ?)",
                     (uid, free_seat(), now))


# ---------------------------------------------------------------- T2 禁止自我檢舉

def test_T2_self_report_forbidden(client, users, conn, free_seat):
    sid = overdue_away_session(client, users, free_seat, "A")
    res = report(client, users["A"], sid)
    assert res.status_code == 403 and res.json()["error"]["code"] == "SELF_REPORT"
    assert conn.execute("SELECT COUNT(*) FROM report WHERE session_id = ?", (sid,)).fetchone()[0] == 0
    assert me(client, users["A"])["current_seat"]["report_count"] == 0
    # 前端也不應顯示自己座位的檢舉按鈕
    assert me(client, users["A"])["current_seat"]["can_report"] is False


def test_T2b_database_trigger_blocks_self_report(conn, client, users, free_seat):
    sid = overdue_away_session(client, users, free_seat, "A")
    uid = conn.execute("SELECT user_id FROM seat_session WHERE session_id = ?", (sid,)).fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError, match="SELF_REPORT"):
        conn.execute("INSERT INTO report(session_id, reporter_id, created_at) VALUES (?, ?, ?)",
                     (sid, uid, clock.iso(clock.now())))


# ---------------------------------------------------------------- T3 暫離未超時

def test_T3_not_overdue(client, users, conn, free_seat):
    sid = overdue_away_session(client, users, free_seat, "A", minutes=20)
    res = report(client, users["B"], sid)
    assert res.status_code == 422 and res.json()["error"]["code"] == "NOT_OVERDUE"
    expected = (config.AWAY_LIMIT_MINUTES - 20) * 60 + 1    # 到「超過 60 分鐘」為止
    assert expected - 10 <= res.json()["error"]["remaining_seconds"] <= expected
    assert conn.execute("SELECT COUNT(*) FROM report WHERE session_id = ?", (sid,)).fetchone()[0] == 0


def test_T3b_cannot_report_occupied_seat(client, users, free_seat):
    sid = sit(client, users["A"], free_seat()).json()["session_id"]
    res = report(client, users["B"], sid)
    assert res.status_code == 422 and res.json()["error"]["code"] == "NOT_AWAY"


# ---------------------------------------------------------------- T4 重複檢舉

def test_T4_duplicate_report(client, users, conn, free_seat):
    sid = overdue_away_session(client, users, free_seat, "A")
    first = report(client, users["B"], sid)
    assert first.status_code == 201 and first.json()["status"] == "pending"
    again = report(client, users["B"], sid)
    assert again.status_code == 409 and again.json()["error"]["code"] == "DUPLICATE_REPORT"
    row = conn.execute("SELECT status FROM seat_session WHERE session_id = ?", (sid,)).fetchone()
    assert row["status"] == "away"
    assert conn.execute("SELECT COUNT(*) FROM report WHERE session_id = ?", (sid,)).fetchone()[0] == 1


# ---------------------------------------------------------------- T5 一人檢舉即通知館員

def test_T5_single_report_notifies_admin(client, users, conn, free_seat):
    sid, rid = reported_session(client, users, free_seat)
    # 座位不會被立即釋出，維持暫離（可檢舉）狀態，等待館員處理
    cur = me(client, users["A"])["current_seat"]
    assert cur["status"] == "away" and cur["is_overdue"] and cur["report_count"] == 1
    assert "deadline" not in cur and "flagged_at" not in cur
    admin_notes = client.get("/api/me/notifications", headers=users["admin"]).json()["items"]
    assert admin_notes[0]["type"] == "report_filed" and admin_notes[0]["link"] == "#/admin/reports"
    owner_notes = [n["type"] for n in client.get("/api/me/notifications", headers=users["A"]).json()["items"]]
    assert "reported" in owner_notes
    # 已有人檢舉：其他同學看不到檢舉按鈕，也不能再檢舉
    lib = conn.execute("SELECT s.library_id FROM seat_session ss JOIN seat s ON s.seat_id = ss.seat_id "
                       "WHERE ss.session_id = ?", (sid,)).fetchone()[0]
    seat = next(x for x in client.get(f"/api/libraries/{lib}/seats", headers=users["C"]).json()["seats"]
                if x["session_id"] == sid)
    assert seat["can_report"] is False and seat["report_count"] == 1
    res = report(client, users["C"], sid)
    assert res.status_code == 409 and res.json()["error"]["code"] == "ALREADY_REPORTED"
    assert report(client, users["admin"], sid).status_code == 403   # 館員不可檢舉
    libs = client.get("/api/libraries", headers=users["A"]).json()["libraries"]
    assert sum(l["reported"] for l in libs) >= 1


def test_T5b_report_on_reported_seat_is_rejected(client, users, free_seat):
    sid, _ = reported_session(client, users, free_seat)
    # 自我檢舉的判斷優先於其他狀態；已檢舉者再檢舉為重複檢舉
    assert report(client, users["A"], sid).json()["error"]["code"] == "SELF_REPORT"
    assert report(client, users["B"], sid).json()["error"]["code"] == "DUPLICATE_REPORT"


def test_no_automatic_release_without_admin(client, users, conn, free_seat):
    sid, _ = reported_session(client, users, free_seat)
    clock.advance(minutes=180)
    sweep_once()     # 排程只標記超時，不會自動釋出座位
    row = conn.execute("SELECT status FROM seat_session WHERE session_id = ?", (sid,)).fetchone()
    assert row["status"] == "away"
    assert me(client, users["A"])["user"]["violation_count"] == 0


# ---------------------------------------------------------------- T6 館員處理前返回

def test_T6_return_before_admin_confirms(client, users, conn, free_seat):
    sid, rid = reported_session(client, users, free_seat)
    res = client.post(f"/api/sessions/{sid}/return", headers=users["A"])
    assert res.status_code == 200 and res.json()["reports_cleared"] == 1
    data = me(client, users["A"])
    assert data["current_seat"]["status"] == "occupied"
    assert data["current_seat"]["report_count"] == 0
    assert data["user"]["violation_count"] == 0
    statuses = {r[0] for r in conn.execute("SELECT status FROM report WHERE session_id = ?", (sid,))}
    assert statuses == {"cleared"}   # 保留歷史，只改狀態
    # 館員到場時使用者已回座：不能再確認釋出
    res = review(client, users, rid, "confirm")
    assert res.status_code == 409 and res.json()["error"]["code"] == "REPORT_NOT_PENDING"
    assert me(client, users["A"])["current_seat"]["status"] == "occupied"


# ---------------------------------------------------------------- T7 館員確認後釋出

def test_T7_admin_confirm_releases_seat(client, users, conn, free_seat):
    sid, rid = reported_session(client, users, free_seat)
    seat_id = conn.execute("SELECT seat_id FROM seat_session WHERE session_id = ?", (sid,)).fetchone()[0]
    res = review(client, users, rid, "confirm", "物品已收至櫃台")
    assert res.status_code == 200 and res.json()["released"] is True

    row = conn.execute("SELECT status, end_reason FROM seat_session WHERE session_id = ?", (sid,)).fetchone()
    assert row["status"] == "ended" and row["end_reason"] == "admin_release"
    r = conn.execute("SELECT status, review_action, reviewed_by FROM report WHERE report_id = ?", (rid,)).fetchone()
    assert r["status"] == "upheld" and r["review_action"] == "confirm" and r["reviewed_by"]
    data = me(client, users["A"])
    assert data["current_seat"] is None
    assert data["user"]["violation_count"] == 1
    v = client.get("/api/me/violations", headers=users["A"]).json()
    assert v["violation_count"] == 1 and len(v["items"]) == 1
    hist = client.get("/api/me/history", headers=users["A"]).json()["items"]
    assert [h["action"] for h in hist[:2]] == ["admin_release", "admin_confirm_report"]
    b_notes = [n["type"] for n in client.get("/api/me/notifications", headers=users["B"]).json()["items"]]
    assert "report_upheld" in b_notes
    res = client.post(f"/api/sessions/{sid}/return", headers=users["A"])
    assert res.status_code == 409 and res.json()["error"]["code"] == "SEAT_RELEASED"
    again = review(client, users, rid, "confirm")
    assert again.status_code == 409 and again.json()["error"]["code"] == "ALREADY_CONFIRMED"
    assert me(client, users["A"])["user"]["violation_count"] == 1   # 不會重複計算
    assert sit(client, users["C"], seat_id).status_code == 201       # 座位已可被他人使用
    logs = client.get("/api/admin/logs", headers=users["admin"]).json()["items"]
    assert "admin_confirm_report" in [l["action"] for l in logs[:2]]


# ---------------------------------------------------------------- T8 同時入座

def test_T8_concurrent_sit_only_one_wins(client, users, conn, free_seat):
    for _ in range(5):
        seat = free_seat("law")
        barrier = threading.Barrier(2)
        results = {}

        def go(who):
            barrier.wait()
            results[who] = sit(client, users[who], seat)

        threads = [threading.Thread(target=go, args=(w,)) for w in ("B", "C")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        codes = sorted(r.status_code for r in results.values())
        assert codes == [201, 409], {k: v.text for k, v in results.items()}
        loser = next(r for r in results.values() if r.status_code == 409)
        assert loser.json()["error"]["code"] == "SEAT_TAKEN"
        assert conn.execute("SELECT COUNT(*) FROM seat_session WHERE seat_id = ? AND status <> 'ended'",
                            (seat,)).fetchone()[0] == 1
        # 清除，讓下一輪兩人都沒有座位
        for h in (users["B"], users["C"]):
            cur = me(client, h)["current_seat"]
            if cur:
                client.post(f"/api/sessions/{cur['session_id']}/leave", headers=h)


def test_T8b_database_blocks_double_booking(conn, free_seat):
    seat = free_seat()
    uids = [r[0] for r in conn.execute(
        "SELECT user_id FROM users WHERE student_no IN ('113000001', '113000002')")]
    now = clock.iso(clock.now())
    conn.execute("INSERT INTO seat_session(user_id, seat_id, status, started_at) VALUES (?, ?, 'occupied', ?)",
                 (uids[0], seat, now))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO seat_session(user_id, seat_id, status, started_at) VALUES (?, ?, 'occupied', ?)",
                     (uids[1], seat, now))


# ---------------------------------------------------------------- T9 管理員撤銷檢舉

def test_T9_admin_revokes_report(client, users, conn, free_seat):
    sid, rid = reported_session(client, users, free_seat)
    res = review(client, users, rid, "revoke", "誤判")
    assert res.status_code == 200 and res.json()["released"] is False

    cur = me(client, users["A"])["current_seat"]
    assert cur["status"] == "away" and cur["report_count"] == 0
    clock.advance(minutes=30)
    sweep_once()
    data = me(client, users["A"])
    assert data["current_seat"]["status"] == "away"
    assert data["user"]["violation_count"] == 0
    row = conn.execute("SELECT status, reviewed_by, review_note FROM report WHERE report_id = ?", (rid,)).fetchone()
    assert row["status"] == "revoked" and row["reviewed_by"] and row["review_note"] == "誤判"   # 紀錄保留
    logs = client.get("/api/admin/logs", headers=users["admin"]).json()["items"]
    assert logs[0]["action"] == "admin_revoke_report"
    # 撤銷後座位仍是可檢舉，其他同學可以重新檢舉
    assert report(client, users["C"], sid).status_code == 201
    assert review(client, users, rid, "confirm").json()["error"]["code"] == "ALREADY_REVOKED"


def test_T9b_revoke_after_confirm_voids_violation(client, users, conn, free_seat):
    sid, rid = reported_session(client, users, free_seat)
    assert review(client, users, rid, "confirm").status_code == 200
    assert me(client, users["A"])["user"]["violation_count"] == 1
    res = review(client, users, rid, "revoke")
    assert res.status_code == 200 and res.json()["violation_revoked"] is True
    assert me(client, users["A"])["user"]["violation_count"] == 0
    v = conn.execute("SELECT revoked_at FROM violation WHERE session_id = ?", (sid,)).fetchone()
    assert v["revoked_at"] is not None    # 不刪除歷史，只標記撤銷


def test_T9c_revoke_pending_report_and_double_revoke(client, users, free_seat):
    sid = overdue_away_session(client, users, free_seat)
    rid = report(client, users["B"], sid).json()["report_id"]
    assert client.post(f"/api/admin/reports/{rid}/review", json={"action": "revoke"},
                       headers=users["admin"]).status_code == 200
    assert me(client, users["A"])["current_seat"]["report_count"] == 0
    again = client.post(f"/api/admin/reports/{rid}/review", json={"action": "revoke"}, headers=users["admin"])
    assert again.status_code == 409


# ---------------------------------------------------------------- T10 未登入

@pytest.mark.parametrize("method,path", [
    ("get", "/api/libraries"), ("get", "/api/libraries/1/seats"), ("post", "/api/sessions"),
    ("post", "/api/sessions/1/away"), ("post", "/api/sessions/1/return"), ("post", "/api/sessions/1/leave"),
    ("post", "/api/reports"), ("get", "/api/me"), ("get", "/api/me/history"), ("get", "/api/me/reports"),
    ("get", "/api/me/violations"), ("get", "/api/admin/reports"), ("post", "/api/admin/reports/1/review"),
    ("post", "/api/admin/seats/1/release"), ("get", "/api/admin/statistics"),
])
def test_T10_unauthenticated(client, method, path):
    res = getattr(client, method)(path) if method == "get" else client.post(path, json={})
    assert res.status_code == 401 and res.json()["error"]["code"] == "UNAUTHORIZED"


def test_T10b_invalid_token(client):
    res = client.get("/api/me", headers={"Authorization": "Bearer not-a-real-token"})
    assert res.status_code == 401


# ---------------------------------------------------------------- 其他規則

def test_admin_api_requires_admin_role(client, users):
    for path in ("/api/admin/reports", "/api/admin/statistics", "/api/admin/seats"):
        res = client.get(path, headers=users["A"])
        assert res.status_code == 403 and res.json()["error"]["code"] == "FORBIDDEN"


def test_cannot_operate_other_users_session(client, users, free_seat):
    sid = sit(client, users["A"], free_seat()).json()["session_id"]
    for action in ("away", "return", "leave"):
        res = client.post(f"/api/sessions/{sid}/{action}", headers=users["B"])
        assert res.status_code == 403 and res.json()["error"]["code"] == "NOT_OWNER"


def test_away_timer_is_server_side_and_survives_reload(client, users, free_seat):
    sid = sit(client, users["A"], free_seat()).json()["session_id"]
    client.post(f"/api/sessions/{sid}/away", headers=users["A"])
    clock.advance(minutes=11, seconds=28)
    cur = me(client, users["A"])["current_seat"]     # 等同重新整理
    assert cur["status"] == "away"
    # 時鐘是「真實時間 + 偏移」，兩次請求之間可能剛好跨過一秒，容許 1 秒誤差
    extra = cur["away_elapsed_seconds"] - (11 * 60 + 28)
    assert extra in (0, 1)
    assert cur["away_remaining_seconds"] == config.AWAY_LIMIT_MINUTES * 60 - (11 * 60 + 28) - extra
    assert cur["is_overdue"] is False


def test_overdue_seat_becomes_reportable_and_owner_notified(client, users, conn, free_seat):
    sid = overdue_away_session(client, users, free_seat, "A")
    assert sweep_once()["overdue_marked"] >= 1
    lib = conn.execute("SELECT s.library_id FROM seat_session ss JOIN seat s ON s.seat_id = ss.seat_id "
                       "WHERE ss.session_id = ?", (sid,)).fetchone()[0]
    seat = next(s for s in client.get(f"/api/libraries/{lib}/seats", headers=users["B"]).json()["seats"]
                if s["session_id"] == sid)
    assert seat["is_overdue"] and seat["can_report"] and seat["status"] == "away"
    own = next(s for s in client.get(f"/api/libraries/{lib}/seats", headers=users["A"]).json()["seats"]
               if s["session_id"] == sid)
    assert own["is_mine"] and own["can_report"] is False
    types = [n["type"] for n in client.get("/api/me/notifications", headers=users["A"]).json()["items"]]
    assert "away_overdue" in types


def test_leave_and_return_flows(client, users, conn, free_seat):
    seat = free_seat()
    sid = sit(client, users["A"], seat).json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/return", headers=users["A"]).status_code == 409  # 未暫離
    assert client.post(f"/api/sessions/{sid}/away", headers=users["A"]).status_code == 200
    assert client.post(f"/api/sessions/{sid}/away", headers=users["A"]).status_code == 409  # 重複暫離
    assert client.post(f"/api/sessions/{sid}/return", headers=users["A"]).status_code == 200
    assert client.post(f"/api/sessions/{sid}/leave", headers=users["A"]).status_code == 200
    assert me(client, users["A"])["current_seat"] is None
    res = client.post(f"/api/sessions/{sid}/leave", headers=users["A"])
    assert res.status_code == 404 and res.json()["error"]["code"] == "SESSION_NOT_FOUND"
    actions = [h["action"] for h in client.get("/api/me/history", headers=users["A"]).json()["items"]]
    assert actions[:4] == ["leave", "return", "away", "sit"]   # 由新到舊
    # 座位已可被他人使用
    assert sit(client, users["B"], seat).status_code == 201


def test_crowd_rate_counts_only_people_present(client, users, free_seat):
    """人流量 = 使用中人數 ÷ 座位數；暫離者不在館內，不計入人流量（但仍計入使用率）。"""
    def zz():
        libs = client.get("/api/libraries", headers=users["A"]).json()["libraries"]
        return next(l for l in libs if l["name"] == "中正圖書館")

    for l in client.get("/api/libraries", headers=users["A"]).json()["libraries"]:
        assert l["crowd_rate"] == round(l["occupied"] / l["total_seats"], 4)
        assert 0 <= l["crowd_rate"] <= l["utilization"] <= 1

    before = zz()
    sid = sit(client, users["A"], free_seat()).json()["session_id"]
    after_sit = zz()
    assert after_sit["occupied"] == before["occupied"] + 1
    assert after_sit["crowd_rate"] == round((before["occupied"] + 1) / before["total_seats"], 4)

    client.post(f"/api/sessions/{sid}/away", headers=users["A"])
    after_away = zz()
    assert after_away["crowd_rate"] == before["crowd_rate"]        # 暫離：人流量回落
    assert after_away["utilization"] == after_sit["utilization"]   # 座位仍被保留


def test_report_missing_session(client, users):
    res = report(client, users["B"], 999999)
    assert res.status_code == 404 and res.json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_libraries_are_isolated(client, users, conn):
    libs = client.get("/api/libraries", headers=users["A"]).json()["libraries"]
    assert [l["name"] for l in libs] == ["中正圖書館", "達賢圖書館", "商學院圖書館", "法學院圖書館", "綜院圖書館"]
    # 五館都依平面圖：中正（2F～4F 共 1308 席）、達賢（2F～7F 共 683 席）、商學院（233 席）、法學院（2F 共 168 席）、綜院（B1～2F 共 270 席）
    # 暫離含「已檢舉、等待館員處理」的座位（seed：暫離 + 已檢舉）
    expected = {"中正圖書館": (1308, 327, 245 + 3), "達賢圖書館": (683, 133, 114 + 2), "商學院圖書館": (233, 39, 31 + 2),
                "法學院圖書館": (168, 42, 21 + 1), "綜院圖書館": (270, 90, 22 + 1)}
    all_ids = set()
    for l in libs:
        total, avail, away = expected[l["name"]]
        assert (l["total_seats"], l["available"], l["away"]) == (total, avail, away)
        assert l["available"] + l["occupied"] + l["away"] == l["total_seats"]
        assert "flagged" not in l and l["reported"] == expected[l["name"]][2] - (l["away"] - l["reported"])
        seats = client.get(f"/api/libraries/{l['library_id']}/seats", headers=users["A"]).json()["seats"]
        assert len(seats) == total
        nos = [s["seat_no"] for s in seats]
        assert len(set(nos)) == len(nos)
        ids = {s["seat_id"] for s in seats}
        assert not ids & all_ids
        all_ids |= ids


def test_admin_release_and_manual_violation(client, users, conn, free_seat):
    seat = free_seat()
    sit(client, users["A"], seat)
    res = client.post(f"/api/admin/seats/{seat}/release", json={"reason": "物品佔位", "record_violation": True},
                      headers=users["admin"])
    assert res.status_code == 200
    data = me(client, users["A"])
    assert data["current_seat"] is None and data["user"]["violation_count"] == 1
    res = client.post(f"/api/admin/seats/{seat}/release", json={}, headers=users["admin"])
    assert res.status_code == 404


def test_admin_cannot_sit(client, users, free_seat):
    res = sit(client, users["admin"], free_seat())
    assert res.status_code == 403 and res.json()["error"]["code"] == "STUDENT_ONLY"


def test_qr_sit(client, users, conn, free_seat):
    seat = free_seat()
    token = conn.execute("SELECT qr_token FROM seat WHERE seat_id = ?", (seat,)).fetchone()[0]
    info = client.get(f"/api/seats/qr/{token}", headers=users["A"]).json()
    assert info["seat"]["seat_id"] == seat and info["seat"]["status"] == "available"
    res = client.post("/api/sessions", json={"qr_token": token}, headers=users["A"])
    assert res.status_code == 201 and res.json()["seat_id"] == seat
    assert client.get("/api/seats/qr/bogus", headers=users["A"]).status_code == 404


def test_login_and_password_storage(client, conn):
    bad = client.post("/api/auth/login", json={"student_no": "113000001", "password": "wrong"})
    assert bad.status_code == 401
    stored = conn.execute("SELECT password_hash FROM users WHERE student_no = '113000001'").fetchone()[0]
    assert stored.startswith("pbkdf2_sha256$") and "nccu1234" not in stored


def test_logout_invalidates_token(client, users):
    assert client.post("/api/auth/logout", headers=users["C"]).status_code == 200
    assert client.get("/api/me", headers=users["C"]).status_code == 401


def test_profile_masks_student_no(client, users):
    data = me(client, users["A"])["user"]
    assert data["student_no_masked"] != "113000001" and "*" in data["student_no_masked"]


def test_statistics(client, users):
    data = client.get("/api/admin/statistics", headers=users["admin"]).json()
    t = data["totals"]
    assert t["seats"] == 2662 and t["available"] == 631   # 中正 1308、達賢 683、商學院 233、法學院 168、綜院 270 席
    assert len(data["daily_sits"]) == 7 and len(data["libraries"]) == 5
    assert t["reports_total"] >= t["reports_established"] >= 0
    assert t["violations_total"] > 0


def test_dev_fast_forward(client, users, free_seat):
    sid = sit(client, users["A"], free_seat()).json()["session_id"]
    client.post(f"/api/sessions/{sid}/away", headers=users["A"])
    assert client.post(f"/api/dev/sessions/{sid}/fast-forward", json={"minutes": config.AWAY_LIMIT_MINUTES + 1},
                       headers=users["A"]).status_code == 403
    res = client.post(f"/api/dev/sessions/{sid}/fast-forward", json={"minutes": config.AWAY_LIMIT_MINUTES + 1}, headers=users["admin"])
    assert res.status_code == 200
    assert report(client, users["B"], sid).status_code == 201


def test_sit_requires_qr_code(client, users, free_seat):
    """不能只憑座位編號入座，一定要掃描座位上的 QR Code。"""
    seat = free_seat()
    res = client.post("/api/sessions", json={"seat_id": seat}, headers=users["A"])
    assert res.status_code == 400 and res.json()["error"]["code"] == "QR_REQUIRED"
    assert client.post("/api/sessions", json={}, headers=users["A"]).json()["error"]["code"] == "QR_REQUIRED"
    # 學生看平面圖拿不到 QR token（避免不掃碼直接呼叫 API 入座）
    seats = client.get("/api/libraries/1/seats", headers=users["A"]).json()["seats"]
    assert all("qr_token" not in s for s in seats)


def test_sit_uses_scanned_seat_not_selected_seat(client, users, free_seat):
    """在平面圖選了 A 座位，但掃描的是 B 座位的 QR Code：入座 B。"""
    selected, scanned = free_seat(), free_seat()
    res = client.post("/api/sessions", json={"seat_id": selected, "qr_token": seat_qr(scanned)}, headers=users["A"])
    assert res.status_code == 201 and res.json()["seat_id"] == scanned
    me = client.get("/api/me", headers=users["A"]).json()
    assert me["current_seat"]["seat_id"] == scanned
