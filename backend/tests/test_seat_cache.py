"""學生端座位圖共用快取（services.library_seats_json）。

1. 輸出必須與原本的實作（seats_for_library + library_summaries）逐位元組相同，對各種觀看者都一樣：
   自己的座位、檢舉過的座位、被別人檢舉的座位、館員、從沒操作過的學生。
2. 任何寫入之後（即使在同一秒內），下一次請求立刻看到新資料。
3. 同一版本、同一秒內，不同人的請求共用同一份計算結果。
"""
import json
from datetime import datetime, timezone

import pytest

from app import clock, config, db, services
from app.routers.libraries import rules
from conftest import seat_qr


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    base = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr(clock, "now", lambda: base + clock._offset)
    services._seat_cache.clear()


def reference(library_id, viewer):
    """原本的實作（快取前）產生的回應。"""
    c = db.connect()
    try:
        now = clock.now()
        summary = next(l for l in services.library_summaries(c, now=now) if l["library_id"] == library_id)
        body = {"server_time": clock.iso(now), "library": summary,
                "seats": services.seats_for_library(c, library_id, viewer, now=now), "rules": rules()}
        return json.dumps(body, **services._JSON_OPTS).encode("utf-8")
    finally:
        c.close()


def viewer_of(conn, student_no):
    return dict(conn.execute("SELECT user_id, role FROM users WHERE student_no = ?", (student_no,)).fetchone())


def lib_of(conn, seat_id):
    return conn.execute("SELECT library_id FROM seat WHERE seat_id = ?", (seat_id,)).fetchone()[0]


def sit_away(client, h, seat_id):
    sid = client.post("/api/sessions", json={"qr_token": seat_qr(seat_id)}, headers=h).json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/away", headers=h).status_code == 200
    return sid


def test_identical_to_reference_for_every_kind_of_viewer(client, users, conn, free_seat):
    s1, s2, s3 = free_seat(), free_seat(), free_seat()
    sid_a = sit_away(client, users["A"], s1)                  # A：自己的座位（暫離）
    sit_away(client, users["C"], s2)                          # C：暫離超時，沒人檢舉 → 其他學生可檢舉
    clock.advance(minutes=config.AWAY_LIMIT_MINUTES + 1)
    assert client.post("/api/reports", json={"session_id": sid_a}, headers=users["B"]).status_code == 201
    client.post("/api/sessions", json={"qr_token": seat_qr(s3)}, headers=users["B"])   # B：自己也有座位
    lib = lib_of(conn, s1)
    for no, h in (("113000001", "A"), ("113000002", "B"), ("113000003", "C"), ("admin001", "admin")):
        res = client.get(f"/api/libraries/{lib}/seats", headers=users[h])
        assert res.status_code == 200 and res.headers["content-type"] == "application/json"
        assert res.content == reference(lib, viewer_of(conn, no)), h
    # 從沒操作過的示範學生
    other = conn.execute("SELECT student_no FROM users WHERE student_no LIKE '1109%' AND user_id NOT IN "
                         "(SELECT user_id FROM seat_session WHERE status <> 'ended') LIMIT 1").fetchone()[0]
    assert services.library_seats_json(db.connect(), lib, viewer_of(conn, other), rules()) == \
        reference(lib, viewer_of(conn, other))


def test_every_library_matches_reference(client, users, conn):
    for lib in client.get("/api/libraries", headers=users["A"]).json()["libraries"]:
        res = client.get(f"/api/libraries/{lib['library_id']}/seats", headers=users["B"])
        assert res.content == reference(lib["library_id"], viewer_of(conn, "113000002"))


def test_reported_before_but_report_cleared_still_marks_i_reported(client, users, conn, free_seat):
    """回座會讓檢舉解除，但 i_reported（曾檢舉過這筆座位紀錄）仍為 true，與原實作一致。"""
    seat = free_seat()
    sid = sit_away(client, users["A"], seat)
    clock.advance(minutes=config.AWAY_LIMIT_MINUTES + 1)
    assert client.post("/api/reports", json={"session_id": sid}, headers=users["B"]).status_code == 201
    assert client.post(f"/api/sessions/{sid}/return", headers=users["A"]).status_code == 200
    assert client.post(f"/api/sessions/{sid}/away", headers=users["A"]).status_code == 200
    clock.advance(minutes=config.AWAY_LIMIT_MINUTES + 1)
    lib = lib_of(conn, seat)
    res = client.get(f"/api/libraries/{lib}/seats", headers=users["B"])
    assert res.content == reference(lib, viewer_of(conn, "113000002"))
    s = next(x for x in res.json()["seats"] if x["seat_id"] == seat)
    assert s["i_reported"] is True and s["can_report"] is False
    s = next(x for x in client.get(f"/api/libraries/{lib}/seats", headers=users["C"]).json()["seats"]
             if x["seat_id"] == seat)
    assert s["can_report"] is True


def test_write_in_same_second_is_visible_immediately(client, users, conn, free_seat):
    """時鐘凍結在同一秒：入座後重抓，必須看到新狀態（版本號改變 → 快取失效）。"""
    seat = free_seat()
    lib = lib_of(conn, seat)

    def status():
        seats = client.get(f"/api/libraries/{lib}/seats", headers=users["B"]).json()["seats"]
        return next(s for s in seats if s["seat_id"] == seat)["status"]

    assert status() == "available"
    sid = client.post("/api/sessions", json={"qr_token": seat_qr(seat)}, headers=users["A"]).json()["session_id"]
    assert status() == "occupied"
    client.post(f"/api/sessions/{sid}/away", headers=users["A"])
    assert status() == "away"
    client.post(f"/api/sessions/{sid}/leave", headers=users["A"])
    assert status() == "available"


def test_remaining_seconds_follow_the_clock(client, users, conn, free_seat):
    seat = free_seat()
    sit_away(client, users["A"], seat)
    lib = lib_of(conn, seat)

    def remaining():
        seats = client.get(f"/api/libraries/{lib}/seats", headers=users["B"]).json()["seats"]
        return next(s for s in seats if s["seat_id"] == seat)["away_remaining_seconds"]

    first = remaining()
    clock.advance(seconds=7)
    assert remaining() == first - 7


def test_same_version_and_second_is_computed_once(client, users, conn, monkeypatch):
    calls = []
    real = services.seats_for_library
    monkeypatch.setattr(services, "seats_for_library", lambda *a, **k: calls.append(1) or real(*a, **k))
    lib = client.get("/api/libraries", headers=users["A"]).json()["libraries"][0]["library_id"]
    for h in ("A", "B", "C", "admin", "A"):
        assert client.get(f"/api/libraries/{lib}/seats", headers=users[h]).status_code == 200
    assert len(calls) == 1
    clock.advance(seconds=1)
    client.get(f"/api/libraries/{lib}/seats", headers=users["A"])
    assert len(calls) == 2


def test_cache_follows_database_path(client, users, fresh_db, tmp_path, monkeypatch, template_db):
    """測試或重建資料時換了資料庫檔案，不能拿到舊資料庫的快取。"""
    import shutil
    lib = client.get("/api/libraries", headers=users["A"]).json()["libraries"][0]["library_id"]
    first = client.get(f"/api/libraries/{lib}/seats", headers=users["A"])
    other = str(tmp_path / "other.db")
    shutil.copy(template_db, other)
    c = db.connect(other)
    c.execute("UPDATE seat SET zone = '已更換的資料庫' WHERE library_id = ?", (lib,))
    c.close()
    monkeypatch.setattr(config, "DB_PATH", other)
    tok = client.post("/api/auth/login", json={"student_no": "113000001", "password": "nccu1234"}).json()["token"]
    client.cookies.clear()
    res = client.get(f"/api/libraries/{lib}/seats", headers={"Authorization": f"Bearer {tok}"})
    assert first.status_code == 200 and "已更換的資料庫" in res.text


def test_unknown_library_is_404(client, users):
    res = client.get("/api/libraries/9999/seats", headers=users["A"])
    assert res.status_code == 404 and res.json()["error"]["code"] == "LIBRARY_NOT_FOUND"
