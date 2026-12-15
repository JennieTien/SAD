"""檢查腳本專用：館員沒有可登入的測試帳號，直接在「測試用資料庫」簽發館員權杖。

必須設定 SEAT_DB_PATH，且與後端啟動時使用的資料庫相同（避免誤寫 backend/data/seats.db）。
"""
import os
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))


def issue_admin_token() -> str:
    if not os.environ.get("SEAT_DB_PATH"):
        sys.exit("請設定 SEAT_DB_PATH，指向後端啟動時使用的同一個測試資料庫")
    from app import clock, config, db
    from app.security import hash_token, new_token

    token, now = new_token(), clock.now()
    conn = db.connect()
    try:
        uid = conn.execute("SELECT user_id FROM users WHERE role = 'admin' ORDER BY user_id").fetchone()[0]
        conn.execute("INSERT INTO auth_token(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                     (hash_token(token), uid, clock.iso(now),
                      clock.iso(now + timedelta(hours=config.TOKEN_TTL_HOURS))))
    finally:
        conn.close()
    return token
