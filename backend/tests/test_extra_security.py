"""補充測試：安全性（正式模式關閉示範功能、Cookie 屬性、越權存取、注入字串、QR token 不外洩）。"""
import pytest

from app import config, mailer
from conftest import seat_qr


# ---------------------------------------------------------------- DEMO_MODE=0

@pytest.fixture
def production(monkeypatch):
    monkeypatch.setattr(config, "DEMO_MODE", False)


def test_production_mode_disables_all_demo_features(client, users, free_seat, production):
    sid = client.post("/api/sessions", json={"qr_token": seat_qr(free_seat())}, headers=users["A"]).json()["session_id"]
    res = client.post(f"/api/dev/sessions/{sid}/fast-forward", json={"minutes": 61}, headers=users["admin"])
    assert res.status_code == 403 and res.json()["error"]["code"] == "DEMO_DISABLED"
    res = client.post("/api/dev/reseed", headers=users["admin"])
    assert res.status_code == 403 and res.json()["error"]["code"] == "DEMO_DISABLED"
    assert client.post("/api/auth/demo-login", json={"student_no": "113000001"}).status_code == 403
    assert client.get("/api/auth/demo-accounts").json() == {"enabled": False, "accounts": []}
    assert client.post("/api/auth/login", json={"student_no": "113000001", "password": "nccu1234"}).status_code == 403
    methods = client.get("/api/auth/methods").json()
    assert methods["demo_mode"] is False and methods["password_login"] is False
    assert client.get("/api/me", headers=users["A"]).json()["rules"]["demo_mode"] is False


def test_dev_tools_require_admin_even_in_demo_mode(client, users, free_seat):
    sid = client.post("/api/sessions", json={"qr_token": seat_qr(free_seat())}, headers=users["A"]).json()["session_id"]
    assert client.post(f"/api/dev/sessions/{sid}/fast-forward", json={"minutes": 61},
                       headers=users["B"]).status_code == 403
    assert client.post("/api/dev/reseed", headers=users["B"]).status_code == 403
    assert client.post("/api/dev/reseed").status_code == 401


# ---------------------------------------------------------------- Cookie 屬性

def _cookie_header(res, name):
    for v in res.headers.get_list("set-cookie"):
        if v.startswith(name + "="):
            return v.lower()
    raise AssertionError(f"no {name} cookie")


@pytest.mark.parametrize("secure", [False, True])
def test_login_cookie_flags(client, monkeypatch, secure):
    monkeypatch.setattr(config, "COOKIE_SECURE", secure)
    monkeypatch.setattr(config, "SMTP_HOST", "")
    mailer.OUTBOX.clear()
    email = "113000001@g.nccu.edu.tw"
    assert client.post("/api/auth/email/request-code", json={"email": email}).status_code == 200
    code = [m for m in mailer.OUTBOX if m["to"] == email][-1]["code"]
    res = client.post("/api/auth/email/verify", json={"email": email, "code": code})
    assert res.status_code == 200, res.text
    c = _cookie_header(res, config.COOKIE_NAME)
    assert "httponly" in c and "samesite=lax" in c
    assert ("secure" in c.replace("samesite", "")) is secure
    client.cookies.clear()
    mailer.OUTBOX.clear()


@pytest.mark.parametrize("secure", [False, True])
def test_staff_cookie_flags(client, monkeypatch, secure):
    monkeypatch.setattr(config, "COOKIE_SECURE", secure)
    monkeypatch.setattr(config, "STAFF_USERNAME", "library-staff")
    monkeypatch.setattr(config, "STAFF_PASSWORD", "right-pass-123")
    res = client.post("/api/staff/login", json={"username": "library-staff", "password": "right-pass-123"})
    assert res.status_code == 200, res.text
    c = _cookie_header(res, config.STAFF_COOKIE_NAME)
    assert "httponly" in c and "samesite=lax" in c
    assert ("secure" in c.replace("samesite", "")) is secure
    client.cookies.clear()


def test_state_changing_api_rejects_get(client, users, free_seat):
    """SameSite=Lax 只擋跨站 POST；確認寫入類 API 不接受 GET（否則跨站連結就能觸發）。"""
    sid = client.post("/api/sessions", json={"qr_token": seat_qr(free_seat())}, headers=users["A"]).json()["session_id"]
    for path in (f"/api/sessions/{sid}/away", f"/api/sessions/{sid}/leave", "/api/auth/logout",
                 "/api/me/notifications/read-all", "/api/dev/reseed"):
        res = client.get(path, headers=users["A"])
        assert res.status_code in (404, 405), (path, res.status_code)


# ---------------------------------------------------------------- 越權存取（IDOR）

def test_cannot_mark_other_users_notification_read(client, users, conn):
    a_id = conn.execute("SELECT user_id FROM users WHERE student_no = '113000001'").fetchone()[0]
    conn.execute("INSERT INTO notification(user_id, type, title, body, created_at) "
                 "VALUES (?, 'test', 't', 'b', '2026-01-01T00:00:00+00:00')", (a_id,))
    conn.commit()
    nid = conn.execute("SELECT MAX(notification_id) FROM notification").fetchone()[0]
    res = client.post(f"/api/me/notifications/{nid}/read", headers=users["B"])
    assert res.status_code == 404
    assert conn.execute("SELECT read_at FROM notification WHERE notification_id = ?", (nid,)).fetchone()[0] is None
    b_ids = {n["notification_id"] for n in client.get("/api/me/notifications", headers=users["B"]).json()["items"]}
    assert nid not in b_ids


def test_students_cannot_reach_admin_or_staff_data(client, users):
    for path in ("/api/admin/seats", "/api/admin/reports", "/api/admin/reports/1", "/api/admin/statistics",
                 "/api/admin/logs", "/api/discussion/bookings"):
        assert client.get(path, headers=users["A"]).status_code == 403, path
    for path in ("/api/staff/reports", "/api/staff/reports/1"):
        assert client.get(path, headers=users["A"]).status_code == 401, path


def test_qr_tokens_not_exposed_to_students(client, users):
    """學生的座位圖、館別資料都不能拿到 QR token，否則不用到現場就能遠端入座。"""
    for lib in client.get("/api/libraries", headers=users["A"]).json()["libraries"]:
        assert "qr_token" not in lib
        seats = client.get(f"/api/libraries/{lib['library_id']}/seats", headers=users["A"]).json()["seats"]
        assert seats and all("qr_token" not in s for s in seats)
        assert all("user" not in s for s in seats)        # 也不會看到其他人的姓名、學號
    admin_seats = client.get("/api/admin/seats", headers=users["admin"]).json()
    assert "qr_token" in str(admin_seats)


def test_qr_lookup_does_not_leak_owner_identity(client, users, free_seat):
    seat = free_seat()
    client.post("/api/sessions", json={"qr_token": seat_qr(seat)}, headers=users["A"])
    data = client.get(f"/api/seats/qr/{seat_qr(seat)}", headers=users["B"]).json()
    text = str(data)
    assert "113000001" not in text and "測試學生 A" not in text


# ---------------------------------------------------------------- 注入字串

INJECT = ["' OR 1=1 --", "\"; DROP TABLE users; --", "%", "_", "\\", "<script>alert(1)</script>", "😀" * 50]


@pytest.mark.parametrize("q", INJECT)
def test_lobby_search_injection(client, users, conn, q):
    res = client.get("/api/groups", params={"q": q}, headers=users["A"])
    assert res.status_code == 200, res.text
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0


@pytest.mark.parametrize("value", ["1 OR 1=1", "abc", "-1", "0", "1;DROP TABLE seat"])
def test_numeric_params_reject_injection(client, users, value):
    for path, params in (("/api/groups", {"library_id": value}), ("/api/discussion/rooms", {"library_id": value}),
                         ("/api/admin/reports", {"library_id": value})):
        h = users["admin"] if "admin" in path else users["A"]
        res = client.get(path, params=params, headers=h)
        assert res.status_code in (200, 404, 422), (path, value, res.status_code)
    res = client.get(f"/api/libraries/{value}/seats", headers=users["A"])
    assert res.status_code in (404, 422), (value, res.status_code)


@pytest.mark.parametrize("value", ["2026-13-40", "yesterday", "'; --", "2026-01-01T00:00"])
def test_bad_dates_are_422_not_500(client, users, value):
    res = client.get("/api/discussion/rooms", params={"date": value}, headers=users["A"])
    assert res.status_code in (200, 422), (value, res.status_code, res.text[:200])


def test_xss_payload_stored_verbatim_and_returned_as_json(client, users, conn):
    """後端照原樣保存、以 JSON 回傳（跳脫交給前端 esc()）；前端是否安全由 tools/xss_check.py 用瀏覽器驗證。"""
    lib_id = conn.execute("SELECT library_id FROM library WHERE code = 'daxian'").fetchone()[0]
    from datetime import timedelta
    from app import clock, group_services as gs
    d = (gs.local_today(clock.now()) + timedelta(days=5)).isoformat()
    prev = (gs.local_today(clock.now()) + timedelta(days=4)).isoformat()
    payload = "<img src=x onerror=alert(1)>"
    res = client.post("/api/groups", json={
        "group_name": payload, "library_id": lib_id, "activity_date": d, "start_time": "14:00", "end_time": "16:00",
        "min_members": 3, "max_members": 6, "description": payload,
        "recruitment_deadline": f"{prev}T22:00:00+08:00"}, headers=users["A"])
    assert res.status_code == 201, res.text
    gid = res.json()["group_id"] if "group_id" in res.json() else res.json()["group"]["group_id"]
    res = client.get(f"/api/groups/{gid}", headers=users["A"])
    assert res.headers["content-type"].startswith("application/json")
    assert payload in res.text


# ---------------------------------------------------------------- 超大整數（原為 500，已修正為 422）

BIG = "99999999999999999999"     # 超過 SQLite INTEGER（64 位元）範圍


@pytest.mark.parametrize("method,path,params", [
    ("get", "/api/groups", {"library_id": BIG}),
    ("get", "/api/discussion/rooms", {"library_id": BIG}),
    ("get", f"/api/groups/{BIG}", None),
    ("post", f"/api/groups/{BIG}/join", None),
    ("get", f"/api/groups/{BIG}/messages", None),
    ("post", f"/api/sessions/{BIG}/away", None),
    ("post", f"/api/me/notifications/{BIG}/read", None),
    ("get", f"/api/admin/reports/{BIG}", None),
    ("get", "/api/admin/reports", {"library_id": BIG}),
    ("post", f"/api/admin/seats/{BIG}/release", None),
    ("post", "/api/reports", "json"),
    ("post", f"/api/dev/sessions/{BIG}/fast-forward", None),
    ("get", "/api/groups/1/messages", {"after_id": BIG}),
])
def test_huge_integer_ids_are_4xx_not_500(users, method, path, params):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, raise_server_exceptions=False)
    h = users["admin"] if "/admin/" in path else users["A"]
    if params == "json":
        res = c.post(path, json={"session_id": int(BIG)}, headers=h)
    elif method == "get":
        res = c.get(path, params=params, headers=h)
    else:
        res = c.post(path, json={"reason": "x", "record_violation": False}, headers=h)
    assert 400 <= res.status_code < 500, (path, res.status_code)
    assert "error" in res.json() and res.json()["error"]["code"], res.text      # 統一的錯誤格式


def test_unrelated_overflow_error_is_still_500(client, monkeypatch):
    """只把 SQLite 的整數溢位視為輸入錯誤；其他 OverflowError 仍是 500（不能被誤當成使用者錯誤而掩蓋）。"""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.routers import libraries

    def boom(*a, **k):
        raise OverflowError("math range error")
    monkeypatch.setattr(libraries.services, "library_summaries", boom)
    c = TestClient(app, raise_server_exceptions=False)
    tok = c.post("/api/auth/login", json={"student_no": "113000001", "password": "nccu1234"}).json()["token"]
    res = c.get("/api/libraries", headers={"Authorization": f"Bearer {tok}"})
    assert res.status_code == 500 and res.json()["error"]["code"] == "INTERNAL_ERROR"


def test_demo_accounts_are_students_only(client):
    """測試帳號只有學生 A～D；館員沒有可登入的測試帳號。"""
    accounts = client.get("/api/auth/demo-accounts").json()["accounts"]
    assert [(a["student_no"], a["name"], a["role"]) for a in accounts] == [
        (f"11300000{i}", f"測試學生 {c}", "student") for i, c in enumerate("ABCD", 1)]
    assert client.post("/api/auth/demo-login", json={"student_no": "113000004"}).json()["user"]["name"] == "測試學生 D"
    assert client.post("/api/auth/demo-login", json={"student_no": "admin001"}).status_code == 403
    assert client.post("/api/auth/login", json={"student_no": "admin001", "password": "nccu1234"}).status_code == 401
