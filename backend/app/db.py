"""SQLite 連線與交易管理。

- 每個請求使用獨立連線（autocommit 模式，交易以 BEGIN IMMEDIATE 明確開啟）。
- BEGIN IMMEDIATE 會在交易開始時就取得寫入鎖，所有「讀取→檢查→寫入」
  都在同一把鎖內完成，避免同時搶位時的競爭條件。
- 即使後端檢查被繞過，部分唯一索引與觸發器仍會在資料庫層擋下違規寫入。
"""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(path: str | None = None) -> sqlite3.Connection:
    db_path = path or config.DB_PATH
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_db(path: str | None = None) -> None:
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        _migrate(conn)
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """既有資料庫的增量欄位（CREATE TABLE IF NOT EXISTS 不會替舊資料表加欄位）。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(notification)").fetchall()}
    if "link" not in cols:
        # 通知可附帶站內連結（例如揪團詳情 #/groups/12）；NULL 代表沒有連結，舊通知不受影響
        conn.execute("ALTER TABLE notification ADD COLUMN link TEXT")
    user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "email" not in user_cols:
        # 政大信箱（@g.nccu.edu.tw）；第一次以驗證碼登入時才寫入，NULL = 尚未驗證
        conn.execute("ALTER TABLE users ADD COLUMN email TEXT")
    if "email_verified_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN email_verified_at TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_users_email ON users(email) WHERE email IS NOT NULL")
    room_cols = {r[1] for r in conn.execute("PRAGMA table_info(discussion_room)").fetchall()}
    if "min_people" not in room_cols:
        # 討論室最低報到人數（借用要點規定）；舊資料預設 3 人（多數討論空間的規定），重新 seed 可換成各室實際值
        conn.execute("ALTER TABLE discussion_room ADD COLUMN min_people INTEGER NOT NULL DEFAULT 3")
    # 成團即停止招募：舊版觸發器允許加入已成團的揪團，換成新版（schema.sql 重新執行時會以新定義建立）
    old_triggers = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name IN "
        "('trg_member_group_open', 'trg_member_group_open_rejoin') AND sql LIKE '%''formed''%'").fetchall()]
    if old_triggers:
        for name in old_triggers:
            conn.execute(f"DROP TRIGGER {name}")
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    seat_cols = {r[1] for r in conn.execute("PRAGMA table_info(seat)").fetchall()}
    if "floor" not in seat_cols:
        conn.execute("ALTER TABLE seat ADD COLUMN floor TEXT")
    token_cols = {r[1] for r in conn.execute("PRAGMA table_info(auth_token)").fetchall()}
    if "scope" not in token_cols:
        # 既有權杖都是學生端／館員後台的權杖
        conn.execute("ALTER TABLE auth_token ADD COLUMN scope TEXT NOT NULL DEFAULT 'user'")
    report_cols = {r[1] for r in conn.execute("PRAGMA table_info(report)").fetchall()}
    for col, ddl in (("reporter_note", "TEXT"), ("processing_started_at", "TEXT"),
                     ("processing_by", "INTEGER REFERENCES users(user_id)"), ("released_at", "TEXT")):
        if col not in report_cols:
            conn.execute(f"ALTER TABLE report ADD COLUMN {col} {ddl}")
    if "released_at" not in report_cols:
        # 舊資料：已確認釋出的檢舉以覆核時間作為釋出時間
        conn.execute("UPDATE report SET released_at = reviewed_at WHERE status = 'upheld' AND released_at IS NULL")
    # 已移除「待回座」狀態：舊資料庫中的待回座座位改回暫離中（檢舉保留，等待館員處理）
    conn.execute("UPDATE seat_session SET status = 'away' WHERE status = 'flagged'")
    conn.execute("UPDATE report SET status = 'pending' WHERE status = 'escalated'")
    # 舊版場地預約備註含「尚未串接政大討論室預約系統」提示，改為新文字
    conn.execute("UPDATE room_booking SET status_note = '請發起人至政大討論室預約系統完成預約。' "
                 "WHERE status_note LIKE '尚未串接政大討論室預約系統%'")


def is_empty(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT COUNT(*) FROM library").fetchone()[0] == 0


@contextmanager
def transaction(conn: sqlite3.Connection):
    """寫入交易。成功時遞增 state_version，讓所有使用者即時收到更新。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        before = conn.total_changes
        yield conn
        if conn.total_changes != before:
            conn.execute("UPDATE app_meta SET value = value + 1 WHERE key = 'state_version'")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def state_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT value FROM app_meta WHERE key = 'state_version'").fetchone()
    return row[0] if row else 0


def get_db():
    """FastAPI dependency：每個請求一條連線，結束後關閉。"""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
