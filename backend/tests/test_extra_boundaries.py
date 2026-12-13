"""補充測試：邊界值。

時鐘一律凍結（clock.now 固定，只隨 clock.advance 前進），避免真實時鐘跨過整秒造成誤差，
因此可以精確測到 59:59 / 60:00 / 60:01 這種一秒之差的邊界。
"""
from datetime import datetime, timedelta, timezone

import pytest

from app import clock, config, mailer
from app import group_services as gs
from app.main import sweep_once
from app.routers import staff as staff_router
from conftest import seat_qr

LIMIT = config.AWAY_LIMIT_MINUTES * 60


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    base = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setattr(clock, "now", lambda: base + clock._offset)


def away_session(client, h, seat_id):
    res = client.post("/api/sessions", json={"qr_token": seat_qr(seat_id)}, headers=h)
    assert res.status_code == 201, res.text
    sid = res.json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/away", headers=h).status_code == 200
    return sid


def notified(conn, sid):
    return conn.execute("SELECT overdue_notified FROM seat_session WHERE session_id = ?", (sid,)).fetchone()[0]


def overdue_notes(client, h):
    return [n for n in client.get("/api/me/notifications", headers=h).json()["items"] if n["type"] == "away_overdue"]


def seat_view(client, h, seat_id):
    for lib in client.get("/api/libraries", headers=h).json()["libraries"]:
        for s in client.get(f"/api/libraries/{lib['library_id']}/seats", headers=h).json()["seats"]:
            if s["seat_id"] == seat_id:
                return s
    raise AssertionError("seat not found")


# ---------------------------------------------------------------- 暫離 60 分鐘邊界

def test_report_at_59_59_is_rejected_with_1_second_left(client, users, free_seat):
    seat = free_seat()
    sid = away_session(client, users["A"], seat)
    clock.advance(seconds=LIMIT - 1)
    view = seat_view(client, users["B"], seat)
    assert view["is_overdue"] is False and view["can_report"] is False
    assert view["away_remaining_seconds"] == 1
    res = client.post("/api/reports", json={"session_id": sid}, headers=users["B"])
    assert res.status_code == 422 and res.json()["error"]["code"] == "NOT_OVERDUE"
    assert res.json()["error"]["remaining_seconds"] == 1


@pytest.mark.parametrize("extra", [0, 1])
def test_seat_view_sweep_and_report_agree_at_60_00_and_60_01(client, users, conn, free_seat, extra):
    """座位圖（can_report）、背景排程（sweep）、檢舉 API 三條路徑在邊界上的判斷必須一致。
    目前實作：剛好 60:00 就視為超時（>=）。規格寫「超過 60 分鐘」，見測試報告的說明。"""
    seat = free_seat()
    sid = away_session(client, users["A"], seat)
    clock.advance(seconds=LIMIT + extra)
    view = seat_view(client, users["B"], seat)
    assert view["is_overdue"] is True and view["can_report"] is True and view["away_remaining_seconds"] == 0
    sweep_once()
    assert notified(conn, sid) == 1
    res = client.post("/api/reports", json={"session_id": sid}, headers=users["B"])
    assert res.status_code == 201, res.text


def test_sweep_boundary_and_no_duplicate_overdue_notice(client, users, conn, free_seat):
    sid = away_session(client, users["A"], free_seat())
    clock.advance(seconds=LIMIT - 1)
    sweep_once()
    assert notified(conn, sid) == 0
    clock.advance(seconds=1)
    sweep_once()
    assert notified(conn, sid) == 1
    clock.advance(minutes=30)
    assert sweep_once()["overdue_marked"] == 0        # 再跑一次不會重複標記
    assert len(overdue_notes(client, users["A"])) == 1


def test_away_again_restarts_the_timer(client, users, free_seat):
    """暫離 → 回座 → 再暫離：計時從第二次暫離重新開始，不會沿用舊的暫離時間。"""
    seat = free_seat()
    sid = away_session(client, users["A"], seat)
    clock.advance(seconds=LIMIT - 60)
    assert client.post(f"/api/sessions/{sid}/return", headers=users["A"]).status_code == 200
    assert client.post(f"/api/sessions/{sid}/away", headers=users["A"]).status_code == 200
    clock.advance(seconds=120)          # 第一次暫離起算已超過 60 分鐘，但第二次只過了 2 分鐘
    res = client.post("/api/reports", json={"session_id": sid}, headers=users["B"])
    assert res.status_code == 422 and res.json()["error"]["code"] == "NOT_OVERDUE"
    assert res.json()["error"]["remaining_seconds"] == LIMIT - 120


def test_overdue_then_return_then_away_needs_full_hour_again(client, users, conn, free_seat):
    seat = free_seat()
    sid = away_session(client, users["A"], seat)
    clock.advance(seconds=LIMIT + 5)
    sweep_once()
    assert notified(conn, sid) == 1
    assert client.post(f"/api/sessions/{sid}/return", headers=users["A"]).status_code == 200
    assert client.post(f"/api/sessions/{sid}/away", headers=users["A"]).status_code == 200
    assert seat_view(client, users["B"], seat)["can_report"] is False
    assert notified(conn, sid) == 0                   # 再暫離時已重設
    clock.advance(seconds=LIMIT)
    sweep_once()
    assert notified(conn, sid) == 1
    assert len(overdue_notes(client, users["A"])) == 2   # 第二次超時會再通知一次


# ---------------------------------------------------------------- 驗證碼時間邊界

@pytest.fixture
def console_mail(monkeypatch):
    monkeypatch.setattr(config, "SMTP_HOST", "")
    mailer.OUTBOX.clear()
    yield
    mailer.OUTBOX.clear()


def _request_code(client, email):
    return client.post("/api/auth/email/request-code", json={"email": email})


def _code(email):
    return [m for m in mailer.OUTBOX if m["to"] == email][-1]["code"]


def test_code_valid_at_9_59_expired_at_10_00(client, console_mail):
    e1, e2 = "113000001@g.nccu.edu.tw", "113000002@g.nccu.edu.tw"
    assert _request_code(client, e1).status_code == 200
    assert _request_code(client, e2).status_code == 200
    clock.advance(seconds=config.EMAIL_CODE_TTL_MINUTES * 60 - 1)
    ok = client.post("/api/auth/email/verify", json={"email": e1, "code": _code(e1)})
    assert ok.status_code == 200, ok.text
    clock.advance(seconds=1)
    late = client.post("/api/auth/email/verify", json={"email": e2, "code": _code(e2)})
    assert late.status_code != 200
    client.cookies.clear()


def test_resend_at_59s_rejected_at_60s_allowed(client, console_mail):
    email = "113000001@g.nccu.edu.tw"
    assert _request_code(client, email).status_code == 200
    clock.advance(seconds=config.EMAIL_CODE_RESEND_SECONDS - 1)
    res = _request_code(client, email)
    assert res.status_code == 429 and res.json()["error"]["retry_after"] == 1
    clock.advance(seconds=1)
    assert _request_code(client, email).status_code == 200


# ---------------------------------------------------------------- 館員端鎖定 10 分鐘

def test_staff_lockout_lifts_after_10_minutes(client, monkeypatch):
    monkeypatch.setattr(config, "STAFF_USERNAME", "library-staff")
    monkeypatch.setattr(config, "STAFF_PASSWORD", "right-pass-123")
    staff_router._failures.clear()
    t = [1000.0]
    monkeypatch.setattr(staff_router.time, "monotonic", lambda: t[0])
    good = {"username": "library-staff", "password": "right-pass-123"}
    for _ in range(config.STAFF_LOGIN_MAX_FAILURES):
        assert client.post("/api/staff/login", json={**good, "password": "wrong"}).status_code == 401
    assert client.post("/api/staff/login", json=good).status_code == 429     # 鎖定中，正確密碼也不行
    t[0] += config.STAFF_LOGIN_LOCK_MINUTES * 60 - 1
    assert client.post("/api/staff/login", json=good).status_code == 429
    t[0] += 1
    assert client.post("/api/staff/login", json=good).status_code == 200    # 10 分鐘後解除
    client.cookies.clear()
    staff_router._failures.clear()


# ---------------------------------------------------------------- 登入權杖 12 小時

def test_login_token_expires_after_ttl(client, users):
    clock.advance(hours=config.TOKEN_TTL_HOURS, seconds=-1)
    assert client.get("/api/me", headers=users["A"]).status_code == 200
    clock.advance(seconds=1)
    assert client.get("/api/me", headers=users["A"]).status_code == 401


# ---------------------------------------------------------------- QR token 格式異常

@pytest.mark.parametrize("token", [
    " ", "x" * 5000, "' OR '1'='1", "..%2F..%2Fetc%2Fpasswd", "座位一號", "<script>alert(1)</script>", "%00",
])
def test_weird_qr_tokens_are_404_not_500(client, users, token):
    res = client.get(f"/api/seats/qr/{token}", headers=users["A"])
    assert res.status_code in (404, 422), (res.status_code, res.text[:200])
    res = client.post("/api/sessions", json={"qr_token": token}, headers=users["A"])
    assert res.status_code in (404, 422), (res.status_code, res.text[:200])


@pytest.mark.parametrize("body", [{}, {"qr_token": ""}, {"qr_token": None}, {"qr_token": 123}, {"qr_token": []}])
def test_sit_with_missing_or_wrong_type_qr(client, users, body):
    res = client.post("/api/sessions", json=body, headers=users["A"])
    assert 400 <= res.status_code < 500, (res.status_code, res.text[:200])


# ---------------------------------------------------------------- 揪團日期邊界

def _group_body(lib_id, date, **kw):
    prev = (datetime.fromisoformat(date) - timedelta(days=1)).date().isoformat()
    body = {"group_name": "邊界測試", "library_id": lib_id, "activity_date": date,
            "start_time": "14:00", "end_time": "16:00", "min_members": 3, "max_members": 6,
            "description": "", "recruitment_deadline": f"{prev}T22:00:00+08:00"}
    body.update(kw)
    return body


def test_group_date_last_bookable_day_ok_next_day_rejected(client, users, conn):
    lib_id = conn.execute("SELECT library_id FROM library WHERE code = 'daxian'").fetchone()[0]
    meta = client.get("/api/discussion/meta", headers=users["A"]).json()
    last = meta["last_date"]
    res = client.post("/api/groups", json=_group_body(lib_id, last), headers=users["A"])
    assert res.status_code == 201, res.text
    after = (datetime.fromisoformat(last) + timedelta(days=1)).date().isoformat()
    res = client.post("/api/groups", json=_group_body(lib_id, after), headers=users["B"])
    assert res.status_code == 422, res.text


@pytest.mark.parametrize("start,end", [("16:00", "14:00"), ("14:00", "14:00"), ("23:00", "01:00")])
def test_group_end_not_after_start_rejected(client, users, conn, start, end):
    lib_id = conn.execute("SELECT library_id FROM library WHERE code = 'daxian'").fetchone()[0]
    date = (gs.local_today(clock.now()) + timedelta(days=5)).isoformat()
    res = client.post("/api/groups", json=_group_body(lib_id, date, start_time=start, end_time=end),
                      headers=users["A"])
    assert res.status_code == 422, res.text


@pytest.mark.parametrize("mn,mx,ok", [(3, 3, True), (4, 3, False), (1, 6, False)])
def test_group_member_range(client, users, conn, mn, mx, ok):
    lib_id = conn.execute("SELECT library_id FROM library WHERE code = 'daxian'").fetchone()[0]
    date = (gs.local_today(clock.now()) + timedelta(days=5)).isoformat()
    res = client.post("/api/groups", json=_group_body(lib_id, date, min_members=mn, max_members=mx),
                      headers=users["A"])
    assert (res.status_code == 201) is ok, res.text
