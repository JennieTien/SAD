-- =====================================================================
-- 政大圖書館座位共享與反佔位系統 — 資料庫結構 (SQLite)
-- 核心商業規則同時由「資料庫限制」與「後端交易邏輯」保護。
-- 所有時間欄位皆為 UTC ISO-8601 字串（YYYY-MM-DDTHH:MM:SS+00:00），
-- 格式固定，因此可以直接以字串比較大小。
-- =====================================================================

PRAGMA foreign_keys = ON;

-- 10.1 LIBRARY ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS library (
    library_id   INTEGER PRIMARY KEY,
    code         TEXT    NOT NULL UNIQUE,          -- 英文代碼，例如 zhongzheng
    name         TEXT    NOT NULL UNIQUE,
    total_seats  INTEGER NOT NULL CHECK (total_seats >= 0),
    layout_cols  INTEGER NOT NULL DEFAULT 6,       -- 示範座位圖欄數（非實際平面圖）
    sort_order   INTEGER NOT NULL DEFAULT 0
);

-- 10.2 SEAT ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS seat (
    seat_id     INTEGER PRIMARY KEY,
    library_id  INTEGER NOT NULL REFERENCES library(library_id),
    seat_no     TEXT    NOT NULL,
    qr_token    TEXT    NOT NULL UNIQUE,
    zone        TEXT,                              -- 區域名稱（示範用）
    pos_row     INTEGER NOT NULL,                  -- 示範座位圖位置
    pos_col     INTEGER NOT NULL,
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    UNIQUE (library_id, seat_no),                  -- 同館座位不可重複編號
    UNIQUE (library_id, pos_row, pos_col)
);
CREATE INDEX IF NOT EXISTS ix_seat_library ON seat(library_id);

-- 10.3 USER（users，避免與 SQL 保留字 USER 衝突） --------------------------
CREATE TABLE IF NOT EXISTS users (
    user_id          INTEGER PRIMARY KEY,
    student_no       TEXT    NOT NULL UNIQUE,
    name             TEXT    NOT NULL,
    role             TEXT    NOT NULL CHECK (role IN ('student', 'admin')),
    password_hash    TEXT,                         -- PBKDF2-SHA256，不存明文；NULL 代表不可用密碼登入
    auth_provider    TEXT    NOT NULL DEFAULT 'local' CHECK (auth_provider IN ('local', 'nccu_sso')),
    violation_count  INTEGER NOT NULL DEFAULT 0 CHECK (violation_count >= 0),  -- 由 violation 觸發器維護
    created_at       TEXT    NOT NULL
);

-- 登入權杖（只存雜湊值） --------------------------------------------------
CREATE TABLE IF NOT EXISTS auth_token (
    token_hash  TEXT    PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(user_id),
    created_at  TEXT    NOT NULL,
    expires_at  TEXT    NOT NULL
);

-- 政大信箱驗證碼登入 -------------------------------------------------------
-- users.email / users.email_verified_at 由 db._migrate() 加入（既有資料庫也適用）。
-- 驗證碼只存雜湊；result：verified 已登入／superseded 被新驗證碼取代／locked 錯誤次數過多／
-- expired 過期／send_failed 寄信失敗。所有紀錄保留，供頻率限制使用。
CREATE TABLE IF NOT EXISTS email_verification (
    verification_id  INTEGER PRIMARY KEY,
    email            TEXT    NOT NULL,
    code_hash        TEXT    NOT NULL,
    created_at       TEXT    NOT NULL,
    expires_at       TEXT    NOT NULL,
    attempts         INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    consumed_at      TEXT,
    result           TEXT CHECK (result IS NULL OR result IN ('verified', 'superseded', 'locked', 'expired', 'send_failed')),
    request_ip       TEXT
);
CREATE INDEX IF NOT EXISTS ix_email_verification_email ON email_verification(email, created_at);
CREATE INDEX IF NOT EXISTS ix_email_verification_ip ON email_verification(request_ip, created_at);

-- 10.4 SEAT_SESSION ----------------------------------------------------
CREATE TABLE IF NOT EXISTS seat_session (
    session_id        INTEGER PRIMARY KEY,
    user_id           INTEGER NOT NULL REFERENCES users(user_id),
    seat_id           INTEGER NOT NULL REFERENCES seat(seat_id),
    status            TEXT    NOT NULL CHECK (status IN ('occupied', 'away', 'flagged', 'ended')),
    started_at        TEXT    NOT NULL,
    away_since        TEXT,
    overdue_notified  INTEGER NOT NULL DEFAULT 0 CHECK (overdue_notified IN (0, 1)),
    flagged_at        TEXT,
    deadline          TEXT,
    ended_at          TEXT,
    end_reason        TEXT CHECK (end_reason IS NULL OR end_reason IN ('leave', 'switch', 'auto_release', 'admin_release')),
    -- 釋出座位時 session 必須結束（ended ⇔ ended_at 有值）
    CHECK ((status = 'ended') = (ended_at IS NOT NULL)),
    CHECK (status <> 'away'    OR away_since IS NOT NULL),
    CHECK (status <> 'flagged' OR (away_since IS NOT NULL AND flagged_at IS NOT NULL AND deadline IS NOT NULL))
);
-- 規則 1：同一使用者只能有一筆有效座位紀錄（部分唯一索引）
CREATE UNIQUE INDEX IF NOT EXISTS ux_session_active_user ON seat_session(user_id) WHERE status <> 'ended';
-- 規則 2：同一座位不能同時被兩位使用者使用；併發入座時只有一筆能成功寫入
CREATE UNIQUE INDEX IF NOT EXISTS ux_session_active_seat ON seat_session(seat_id) WHERE status <> 'ended';
CREATE INDEX IF NOT EXISTS ix_session_status   ON seat_session(status);
CREATE INDEX IF NOT EXISTS ix_session_started  ON seat_session(started_at);

-- 已結束的 session 不可重新啟用
CREATE TRIGGER IF NOT EXISTS trg_session_no_reopen
BEFORE UPDATE OF status ON seat_session
FOR EACH ROW WHEN OLD.status = 'ended' AND NEW.status <> 'ended'
BEGIN
    SELECT RAISE(ABORT, 'SESSION_ALREADY_ENDED');
END;

-- 10.5 REPORT ----------------------------------------------------------
-- status:
--   pending   已提出，尚未達雙人門檻
--   escalated 已達門檻，座位進入待回座（Flagged）
--   cleared   使用者在期限內回座，檢舉解除
--   upheld    逾時未回座，系統釋出並記違規
--   revoked   館員撤銷（誤檢舉）
--   closed    使用者主動離座／換座／館員釋出，檢舉自然結束
CREATE TABLE IF NOT EXISTS report (
    report_id          INTEGER PRIMARY KEY,
    session_id         INTEGER NOT NULL REFERENCES seat_session(session_id),
    reporter_id        INTEGER NOT NULL REFERENCES users(user_id),
    created_at         TEXT    NOT NULL,
    status             TEXT    NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'escalated', 'cleared', 'upheld', 'revoked', 'closed')),
    threshold_reached  INTEGER NOT NULL DEFAULT 0 CHECK (threshold_reached IN (0, 1)),
    reviewed_by        INTEGER REFERENCES users(user_id),
    reviewed_at        TEXT,
    review_action      TEXT CHECK (review_action IS NULL OR review_action IN ('confirm', 'revoke')),
    review_note        TEXT,
    -- 規則 3：同一使用者不能重複檢舉同一筆 session
    UNIQUE (session_id, reporter_id)
);
CREATE INDEX IF NOT EXISTS ix_report_session ON report(session_id);

-- 規則 4：reporter_id 不得等於該 session 的 user_id（資料庫層防自我檢舉）
CREATE TRIGGER IF NOT EXISTS trg_report_no_self_insert
BEFORE INSERT ON report
FOR EACH ROW WHEN NEW.reporter_id = (SELECT user_id FROM seat_session WHERE session_id = NEW.session_id)
BEGIN
    SELECT RAISE(ABORT, 'SELF_REPORT');
END;

CREATE TRIGGER IF NOT EXISTS trg_report_no_self_update
BEFORE UPDATE OF reporter_id, session_id ON report
FOR EACH ROW WHEN NEW.reporter_id = (SELECT user_id FROM seat_session WHERE session_id = NEW.session_id)
BEGIN
    SELECT RAISE(ABORT, 'SELF_REPORT');
END;

-- 10.6 VIOLATION -------------------------------------------------------
CREATE TABLE IF NOT EXISTS violation (
    violation_id  INTEGER PRIMARY KEY,
    session_id    INTEGER NOT NULL UNIQUE REFERENCES seat_session(session_id),  -- 每筆 session 最多一次違規
    user_id       INTEGER NOT NULL REFERENCES users(user_id),
    created_at    TEXT    NOT NULL,
    reason        TEXT    NOT NULL,
    revoked_at    TEXT,                            -- 館員撤銷時標記，不刪除歷史
    revoked_by    INTEGER REFERENCES users(user_id)
);
CREATE INDEX IF NOT EXISTS ix_violation_user ON violation(user_id);

-- users.violation_count 只由違規資料推導：新增 +1、撤銷 -1
CREATE TRIGGER IF NOT EXISTS trg_violation_count_insert
AFTER INSERT ON violation
FOR EACH ROW WHEN NEW.revoked_at IS NULL
BEGIN
    UPDATE users SET violation_count = violation_count + 1 WHERE user_id = NEW.user_id;
END;

CREATE TRIGGER IF NOT EXISTS trg_violation_count_revoke
AFTER UPDATE OF revoked_at ON violation
FOR EACH ROW WHEN OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL
BEGIN
    UPDATE users SET violation_count = violation_count - 1 WHERE user_id = NEW.user_id;
END;

-- 操作紀錄 ---------------------------------------------------------------
-- user_id：座位擁有者（顯示在個人檔案）；actor_id：實際執行者（學生本人、館員或 NULL=系統）
CREATE TABLE IF NOT EXISTS activity_log (
    log_id      INTEGER PRIMARY KEY,
    user_id     INTEGER REFERENCES users(user_id),
    actor_id    INTEGER REFERENCES users(user_id),
    session_id  INTEGER REFERENCES seat_session(session_id),
    seat_id     INTEGER REFERENCES seat(seat_id),
    action      TEXT    NOT NULL,
    detail      TEXT,
    created_at  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_log_user  ON activity_log(user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_log_actor ON activity_log(actor_id, created_at);

-- 站內通知 ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notification (
    notification_id  INTEGER PRIMARY KEY,
    user_id          INTEGER NOT NULL REFERENCES users(user_id),
    type             TEXT    NOT NULL,
    title            TEXT    NOT NULL,
    body             TEXT    NOT NULL,
    created_at       TEXT    NOT NULL,
    read_at          TEXT
);
CREATE INDEX IF NOT EXISTS ix_notification_user ON notification(user_id, created_at);

-- 即時更新用的狀態版本號（每次寫入交易遞增，SSE 據此推播） -------------------
CREATE TABLE IF NOT EXISTS app_meta (
    key    TEXT PRIMARY KEY,
    value  INTEGER NOT NULL
);
INSERT OR IGNORE INTO app_meta(key, value) VALUES ('state_version', 0);
