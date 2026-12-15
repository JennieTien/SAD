import os
import shutil
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["SEAT_IGNORE_DOTENV"] = "1"     # 測試不讀取 backend/.env，避免真的寄信
os.environ.setdefault("ENABLE_SCHEDULER", "0")
os.environ.setdefault("AUTO_SEED", "0")
os.environ.setdefault("DEMO_MODE", "1")

from fastapi.testclient import TestClient  # noqa: E402

from app import clock, config, db, seed  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_token, new_token  # noqa: E402


@pytest.fixture(scope="session")
def template_db(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("tpl") / "template.db")
    seed.seed(reset=True, path=path)
    # 合併 WAL，確保複製出的檔案完整
    conn = db.connect(path)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.close()
    return path


@pytest.fixture(autouse=True)
def fresh_db(template_db, tmp_path, monkeypatch):
    path = str(tmp_path / "test.db")
    shutil.copy(template_db, path)
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(config, "ENABLE_SCHEDULER", False)
    monkeypatch.setattr(config, "AUTO_SEED", False)
    clock.reset()
    yield path
    clock.reset()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def conn(fresh_db):
    c = db.connect(fresh_db)
    yield c
    c.close()


def _login(client, student_no):
    res = client.post("/api/auth/login", json={"student_no": student_no, "password": seed.DEMO_PASSWORD})
    assert res.status_code == 200, res.text
    client.cookies.clear()   # 測試一律用 Bearer，避免 cookie 在不同帳號間共用
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _admin_headers(conn):
    """館員沒有可登入的測試帳號，測試直接簽發權杖。"""
    uid = conn.execute("SELECT user_id FROM users WHERE role = 'admin'").fetchone()[0]
    token, now = new_token(), clock.now()
    conn.execute("INSERT INTO auth_token(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                 (hash_token(token), uid, clock.iso(now), clock.iso(now + timedelta(hours=config.TOKEN_TTL_HOURS))))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def users(client, conn):
    return {
        "A": _login(client, "113000001"),
        "B": _login(client, "113000002"),
        "C": _login(client, "113000003"),
        "admin": _admin_headers(conn),
    }


@pytest.fixture
def seat_of(conn):
    def find(library_code, seat_no):
        row = conn.execute(
            "SELECT s.seat_id FROM seat s JOIN library l ON l.library_id = s.library_id "
            "WHERE l.code = ? AND s.seat_no = ?", (library_code, str(seat_no))).fetchone()
        return row[0]
    return find


@pytest.fixture
def free_seat(conn):
    """回傳指定館別中目前空著的座位（每次呼叫回傳不同座位）。"""
    used = set()

    def find(library_code="zhongzheng"):
        rows = conn.execute(
            "SELECT s.seat_id FROM seat s JOIN library l ON l.library_id = s.library_id "
            "WHERE l.code = ? AND NOT EXISTS (SELECT 1 FROM seat_session ss "
            "WHERE ss.seat_id = s.seat_id AND ss.status <> 'ended') ORDER BY s.seat_id",
            (library_code,)).fetchall()
        for (sid,) in rows:
            if sid not in used:
                used.add(sid)
                return sid
        raise AssertionError("no free seat")
    return find


def seat_qr(seat_id):
    """測試用：取得座位的 QR token（入座必須以 QR Code 進行）。"""
    c = db.connect(config.DB_PATH)
    try:
        row = c.execute("SELECT qr_token FROM seat WHERE seat_id = ?", (seat_id,)).fetchone()
        return row[0] if row else f"no-such-seat-{seat_id}"
    finally:
        c.close()
