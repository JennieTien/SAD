"""政大信箱驗證碼登入。驗證碼一律從 mailer.OUTBOX（開發模式的寄件匣）讀取，模擬使用者收信。"""
import smtplib

import pytest

from app import clock, config, mailer

DOMAIN = "@g.nccu.edu.tw"


@pytest.fixture(autouse=True)
def console_mail(monkeypatch):
    monkeypatch.setattr(config, "SMTP_HOST", "")
    mailer.OUTBOX.clear()
    yield
    mailer.OUTBOX.clear()


def request(client, email):
    return client.post("/api/auth/email/request-code", json={"email": email})


def verify(client, email, code, name=None):
    body = {"email": email, "code": code}
    if name is not None:
        body["name"] = name
    res = client.post("/api/auth/email/verify", json=body)
    client.cookies.clear()
    return res


def inbox_code(email):
    return [m for m in mailer.OUTBOX if m["to"] == email][-1]["code"]


def wrong(code):
    return f"{(int(code) + 1) % 10**6:06d}"


@pytest.mark.parametrize("email", [
    "someone@gmail.com", "113000001@nccu.edu.tw", "113000001@g.nccu.edu.tw.evil.com",
    "a b@g.nccu.edu.tw", "@g.nccu.edu.tw", "",
])
def test_only_nccu_google_mail_accepted(client, email):
    res = request(client, email)
    assert res.status_code == 422
    assert mailer.OUTBOX == []


def test_new_user_signs_up_with_code(client, conn):
    email = "112999001" + DOMAIN
    res = request(client, email.upper())                 # 大小寫不分
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["email"] == email and data["is_new_user"] is True and data["expires_in"] == 600
    msg = mailer.OUTBOX[-1]
    assert msg["to"] == email and msg["code"] in msg["subject"] and "10 分鐘內有效" in msg["body"]
    code = inbox_code(email)

    res = verify(client, email, code)                    # 第一次登入要填姓名，且不消耗嘗試次數
    assert res.status_code == 422 and res.json()["error"]["code"] == "NAME_REQUIRED"
    res = verify(client, email, code, name="王小明")
    assert res.status_code == 200, res.text
    h = {"Authorization": f"Bearer {res.json()['token']}"}
    me = client.get("/api/me", headers=h).json()["user"]
    assert me["name"] == "王小明" and me["role"] == "student" and me["email"] == email and me["email_verified_at"]
    row = conn.execute("SELECT student_no, password_hash FROM users WHERE email = ?", (email,)).fetchone()
    assert row["student_no"] == "112999001" and row["password_hash"] is None

    # 第二次登入不需要姓名
    clock.advance(seconds=61)
    assert request(client, email).json()["is_new_user"] is False
    assert verify(client, email, inbox_code(email)).status_code == 200


def test_only_student_number_is_enough(client):
    res = request(client, "112999002")
    assert res.status_code == 200 and res.json()["email"] == "112999002" + DOMAIN


def test_existing_account_is_linked_by_student_number(client, conn):
    email = "113000001" + DOMAIN
    assert request(client, email).json()["is_new_user"] is False
    res = verify(client, email, inbox_code(email))
    assert res.status_code == 200
    assert res.json()["user"]["name"] == "測試學生 A"
    assert conn.execute("SELECT email FROM users WHERE student_no = '113000001'").fetchone()[0] == email


def test_code_is_single_use_and_hashed(client, conn):
    email = "113000002" + DOMAIN
    request(client, email)
    code = inbox_code(email)
    stored = conn.execute("SELECT code_hash FROM email_verification WHERE email = ?", (email,)).fetchone()[0]
    assert code not in stored and len(stored) == 64
    assert verify(client, email, code).status_code == 200
    res = verify(client, email, code)
    assert res.status_code == 400 and res.json()["error"]["code"] == "CODE_NOT_FOUND"


def test_wrong_code_attempts_then_locked(client):
    email = "113000002" + DOMAIN
    request(client, email)
    code = inbox_code(email)
    for left in (4, 3, 2, 1):
        res = verify(client, email, wrong(code))
        assert res.status_code == 400 and res.json()["error"]["remaining_attempts"] == left
    res = verify(client, email, wrong(code))
    assert res.status_code == 429 and res.json()["error"]["code"] == "TOO_MANY_ATTEMPTS"
    res = verify(client, email, code)                     # 鎖定後正確的驗證碼也不能用
    assert res.status_code == 400 and res.json()["error"]["code"] == "CODE_NOT_FOUND"
    assert verify(client, email, "12ab56").json()["error"]["code"] == "INVALID_CODE_FORMAT"


def test_code_expires(client):
    email = "113000003" + DOMAIN
    request(client, email)
    clock.advance(minutes=10, seconds=1)
    res = verify(client, email, inbox_code(email))
    assert res.status_code == 400 and res.json()["error"]["code"] == "CODE_EXPIRED"


def test_resend_cooldown_and_old_code_invalidated(client):
    email = "113000003" + DOMAIN
    request(client, email)
    first = inbox_code(email)
    res = request(client, email)
    assert res.status_code == 429 and res.json()["error"]["code"] == "RESEND_TOO_SOON"
    assert 0 < res.json()["error"]["retry_after"] <= 60
    clock.advance(seconds=61)
    assert request(client, email).status_code == 200
    second = inbox_code(email)
    if first != second:
        assert verify(client, email, first).json()["error"]["code"] == "INVALID_CODE"
    assert verify(client, email, second).status_code == 200


def test_hourly_limit(client):
    email = "112999003" + DOMAIN
    for _ in range(config.EMAIL_CODE_MAX_PER_HOUR):
        assert request(client, email).status_code == 200
        clock.advance(seconds=61)
    res = request(client, email)
    assert res.status_code == 429 and res.json()["error"]["code"] == "TOO_MANY_REQUESTS"
    clock.advance(hours=1)
    assert request(client, email).status_code == 200


def test_dev_code_only_in_demo_mode_without_smtp(client, monkeypatch):
    res = request(client, "112999004" + DOMAIN).json()
    assert res["delivery"] == "console" and res["dev_code"] == inbox_code("112999004" + DOMAIN)
    monkeypatch.setattr(config, "DEMO_MODE", False)
    res = request(client, "112999005" + DOMAIN)
    assert res.status_code == 503 and res.json()["error"]["code"] == "MAIL_NOT_CONFIGURED"


def test_smtp_delivery(client, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent.append(("connect", host, port))

        def starttls(self):
            sent.append(("starttls",))

        def login(self, user, pw):
            sent.append(("login", user))

        def send_message(self, msg):
            sent.append(("send", msg["To"], msg["Subject"]))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.edu")
    monkeypatch.setattr(config, "SMTP_USER", "noreply@g.nccu.edu.tw")
    monkeypatch.setattr(config, "SMTP_FROM", "noreply@g.nccu.edu.tw")
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    res = request(client, "113000001" + DOMAIN).json()
    assert res["delivery"] == "email" and "dev_code" not in res          # 真的寄信時不回傳驗證碼
    assert sent[0] == ("connect", "smtp.example.edu", 587) and ("starttls",) in sent
    assert sent[-1][0] == "send" and sent[-1][1] == "113000001" + DOMAIN and mailer.OUTBOX == []


def test_smtp_failure_does_not_block_retry(client, monkeypatch):
    class Broken:
        def __init__(self, *a, **k):
            raise OSError("connection refused")

    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.edu")
    monkeypatch.setattr(smtplib, "SMTP", Broken)
    res = request(client, "113000001" + DOMAIN)
    assert res.status_code == 502 and res.json()["error"]["code"] == "MAIL_SEND_FAILED"
    monkeypatch.setattr(config, "SMTP_HOST", "")
    assert request(client, "113000001" + DOMAIN).status_code == 200     # 寄信失敗不算冷卻時間


def test_password_login_only_in_demo_mode(client, monkeypatch):
    monkeypatch.setattr(config, "DEMO_MODE", False)
    res = client.post("/api/auth/login", json={"student_no": "113000001", "password": "nccu1234"})
    assert res.status_code == 403 and res.json()["error"]["code"] == "PASSWORD_LOGIN_DISABLED"
    assert client.get("/api/auth/methods").json()["password_login"] is False


def test_cannot_create_admin_and_email_is_unique(client, conn):
    email = "112999006" + DOMAIN
    request(client, email)
    verify(client, email, inbox_code(email), name="新同學")
    assert conn.execute("SELECT role FROM users WHERE email = ?", (email,)).fetchone()[0] == "student"
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE users SET email = ? WHERE student_no = '113000002'", (email,))
