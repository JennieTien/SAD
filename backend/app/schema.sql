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
    floor       TEXT,                              -- 樓層（可空白；由座位 CSV 匯入）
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
    expires_at  TEXT    NOT NULL,
    -- user：學生端／館員後台；staff：圖書館管理員端（共用帳號），兩種權杖互不通用
    scope       TEXT    NOT NULL DEFAULT 'user' CHECK (scope IN ('user', 'staff'))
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
    -- away 且 away_since 超過 AWAY_LIMIT_MINUTES = 可檢舉（由後端計算，不另存狀態）
    status            TEXT    NOT NULL CHECK (status IN ('occupied', 'away', 'ended')),
    started_at        TEXT    NOT NULL,
    away_since        TEXT,
    overdue_notified  INTEGER NOT NULL DEFAULT 0 CHECK (overdue_notified IN (0, 1)),
    ended_at          TEXT,
    end_reason        TEXT CHECK (end_reason IS NULL OR end_reason IN ('leave', 'switch', 'admin_release')),
    -- 釋出座位時 session 必須結束（ended ⇔ ended_at 有值）
    CHECK ((status = 'ended') = (ended_at IS NOT NULL)),
    CHECK (status <> 'away' OR away_since IS NOT NULL)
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
--   pending   已提出並通知館員，等待館員到場處理（座位仍為暫離／可檢舉）
--   cleared   館員確認前使用者已回座，檢舉解除
--   upheld    館員收走物品並確認，座位釋出並記違規
--   revoked   館員撤銷（誤檢舉）
--   closed    使用者主動離座／換座／館員釋出，檢舉自然結束
-- 管理員端的案件狀態由此推導：pending 且未開始處理 = 待處理；pending 且已開始處理 = 處理中；
-- upheld = 已釋出。紀錄一律保留、不刪除。
CREATE TABLE IF NOT EXISTS report (
    report_id          INTEGER PRIMARY KEY,
    session_id         INTEGER NOT NULL REFERENCES seat_session(session_id),
    reporter_id        INTEGER NOT NULL REFERENCES users(user_id),
    created_at         TEXT    NOT NULL,
    status             TEXT    NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'cleared', 'upheld', 'revoked', 'closed')),
    reviewed_by        INTEGER REFERENCES users(user_id),
    reviewed_at        TEXT,
    review_action      TEXT CHECK (review_action IS NULL OR review_action IN ('confirm', 'revoke')),
    review_note        TEXT,
    reporter_note      TEXT,                       -- 檢舉者的補充說明（選填）
    processing_started_at TEXT,                    -- 管理員按下「開始處理」的時間
    processing_by      INTEGER REFERENCES users(user_id),
    released_at        TEXT,                       -- 館員確認並釋出座位的時間（只會寫入一次）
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

-- 釋出時間一經寫入就不可再改（避免重複釋出覆蓋紀錄）
CREATE TRIGGER IF NOT EXISTS trg_report_release_once
BEFORE UPDATE OF released_at ON report
FOR EACH ROW WHEN OLD.released_at IS NOT NULL AND NEW.released_at IS NOT OLD.released_at
BEGIN
    SELECT RAISE(ABORT, 'ALREADY_RELEASED');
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

-- =====================================================================
-- 討論室揪團（Discussion Room Grouping）
-- 日期／時段使用台灣當地時間（activity_date = YYYY-MM-DD，start_time = HH:MM，固定兩位數可直接字串比較），
-- 另存 starts_at / ends_at（UTC ISO）供排程比較。所有資料只改狀態、不刪除。
-- =====================================================================

-- 討論室（目前為示範資料，尚未串接政大討論室預約系統） ---------------------------
CREATE TABLE IF NOT EXISTS discussion_room (
    room_id      INTEGER PRIMARY KEY,
    library_id   INTEGER NOT NULL REFERENCES library(library_id),
    room_no      TEXT    NOT NULL,                 -- 討論室編號，例如 DX-02
    room_name    TEXT    NOT NULL,
    capacity     INTEGER NOT NULL CHECK (capacity BETWEEN 2 AND 30),   -- 借用人數上限
    -- 最低報到人數：依「國立政治大學圖書館討論空間借用要點」（111.10.21 修訂）第二點，
    -- 預約時須登記此人數的借用者、報到時未滿此人數視同放棄；揪團的最低成團人數不得少於此值。
    min_people   INTEGER NOT NULL DEFAULT 3 CHECK (min_people >= 1),
    description  TEXT,
    is_active    INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    UNIQUE (library_id, room_no),
    CHECK (min_people <= capacity)
);
CREATE INDEX IF NOT EXISTS ix_room_library ON discussion_room(library_id);

-- 討論室預約 -------------------------------------------------------------
-- source：mock_external = 測試資料（模擬學校系統中他人的預約）；group = 揪團成團後產生的預約申請
-- booking_status：pending 已成團待確認場地預約／confirmed 已確認／failed 預約失敗／cancelled 已取消
-- 揪團成團「不等於」場地預約成功：尚未串接學校系統時一律停在 pending，由館員確認。
CREATE TABLE IF NOT EXISTS room_booking (
    booking_id      INTEGER PRIMARY KEY,
    room_id         INTEGER NOT NULL REFERENCES discussion_room(room_id),
    organizer_id    INTEGER NOT NULL REFERENCES users(user_id),
    group_id        INTEGER UNIQUE REFERENCES group_invitation(group_id),   -- 每個揪團最多一筆預約
    booking_date    TEXT    NOT NULL,
    start_time      TEXT    NOT NULL,
    end_time        TEXT    NOT NULL,
    booking_status  TEXT    NOT NULL CHECK (booking_status IN ('pending', 'confirmed', 'failed', 'cancelled')),
    source          TEXT    NOT NULL CHECK (source IN ('mock_external', 'group')),
    external_ref    TEXT,                       -- 未來串接學校系統時的預約編號
    status_note     TEXT,
    reviewed_by     INTEGER REFERENCES users(user_id),
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL,
    CHECK (start_time < end_time),
    CHECK (source <> 'group' OR group_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_booking_room_date ON room_booking(room_id, booking_date);

-- 同一個討論室不能在相同日期、重疊時段有兩筆有效預約
CREATE TRIGGER IF NOT EXISTS trg_booking_no_overlap_insert
BEFORE INSERT ON room_booking
FOR EACH ROW WHEN NEW.booking_status IN ('pending', 'confirmed') AND EXISTS (
    SELECT 1 FROM room_booking b
    WHERE b.room_id = NEW.room_id AND b.booking_date = NEW.booking_date
      AND b.booking_status IN ('pending', 'confirmed')
      AND b.start_time < NEW.end_time AND NEW.start_time < b.end_time)
BEGIN
    SELECT RAISE(ABORT, 'ROOM_DOUBLE_BOOKED');
END;

CREATE TRIGGER IF NOT EXISTS trg_booking_no_overlap_update
BEFORE UPDATE OF booking_status, room_id, booking_date, start_time, end_time ON room_booking
FOR EACH ROW WHEN NEW.booking_status IN ('pending', 'confirmed') AND EXISTS (
    SELECT 1 FROM room_booking b
    WHERE b.booking_id <> NEW.booking_id
      AND b.room_id = NEW.room_id AND b.booking_date = NEW.booking_date
      AND b.booking_status IN ('pending', 'confirmed')
      AND b.start_time < NEW.end_time AND NEW.start_time < b.end_time)
BEGIN
    SELECT RAISE(ABORT, 'ROOM_DOUBLE_BOOKED');
END;

-- 揪團 -----------------------------------------------------------------
-- status：recruiting 招募中 → formed 已成團（達最低人數）／failed 未成團（截止仍未達標）／cancelled 已取消
-- 「已結束」由 ends_at 推導。
CREATE TABLE IF NOT EXISTS group_invitation (
    group_id              INTEGER PRIMARY KEY,
    organizer_id          INTEGER NOT NULL REFERENCES users(user_id),
    group_name            TEXT    NOT NULL CHECK (length(trim(group_name)) BETWEEN 1 AND 60),
    library_id            INTEGER NOT NULL REFERENCES library(library_id),
    room_id               INTEGER NOT NULL REFERENCES discussion_room(room_id),
    activity_date         TEXT    NOT NULL,
    start_time            TEXT    NOT NULL,
    end_time              TEXT    NOT NULL,
    starts_at             TEXT    NOT NULL,
    ends_at               TEXT    NOT NULL,
    min_members           INTEGER NOT NULL CHECK (min_members >= 2),
    max_members           INTEGER NOT NULL,
    description           TEXT    NOT NULL DEFAULT '',
    recruitment_deadline  TEXT    NOT NULL,      -- UTC ISO
    status                TEXT    NOT NULL DEFAULT 'recruiting'
                          CHECK (status IN ('recruiting', 'formed', 'failed', 'cancelled')),
    created_at            TEXT    NOT NULL,
    formed_at             TEXT,
    closed_at             TEXT,                  -- 未成團／取消的時間
    deadline_reminded     INTEGER NOT NULL DEFAULT 0 CHECK (deadline_reminded IN (0, 1)),
    activity_reminded     INTEGER NOT NULL DEFAULT 0 CHECK (activity_reminded IN (0, 1)),
    CHECK (max_members >= min_members),
    CHECK (start_time < end_time),
    CHECK (recruitment_deadline <= starts_at),
    CHECK (status <> 'formed' OR formed_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_group_status ON group_invitation(status, recruitment_deadline);
CREATE INDEX IF NOT EXISTS ix_group_room_date ON group_invitation(room_id, activity_date);

-- 討論室必須屬於所選圖書館
CREATE TRIGGER IF NOT EXISTS trg_group_room_library
BEFORE INSERT ON group_invitation
FOR EACH ROW WHEN NEW.library_id IS NOT (SELECT library_id FROM discussion_room WHERE room_id = NEW.room_id)
BEGIN
    SELECT RAISE(ABORT, 'ROOM_LIBRARY_MISMATCH');
END;

-- 最低成團人數不得少於討論室的最低報到人數（學校規定），否則成團後也無法完成預約與報到
CREATE TRIGGER IF NOT EXISTS trg_group_room_min_people
BEFORE INSERT ON group_invitation
FOR EACH ROW WHEN NEW.min_members < (SELECT min_people FROM discussion_room WHERE room_id = NEW.room_id)
BEGIN
    SELECT RAISE(ABORT, 'ROOM_MIN_PEOPLE');
END;

-- 同一討論室、同一天、重疊時段：不能同時有兩個進行中的揪團，也不能和有效預約重疊
CREATE TRIGGER IF NOT EXISTS trg_group_room_conflict
BEFORE INSERT ON group_invitation
FOR EACH ROW WHEN EXISTS (
        SELECT 1 FROM group_invitation g
        WHERE g.room_id = NEW.room_id AND g.activity_date = NEW.activity_date
          AND g.status IN ('recruiting', 'formed')
          AND g.start_time < NEW.end_time AND NEW.start_time < g.end_time)
    OR EXISTS (
        SELECT 1 FROM room_booking b
        WHERE b.room_id = NEW.room_id AND b.booking_date = NEW.activity_date
          AND b.booking_status IN ('pending', 'confirmed')
          AND b.start_time < NEW.end_time AND NEW.start_time < b.end_time)
BEGIN
    SELECT RAISE(ABORT, 'ROOM_TIME_CONFLICT');
END;

-- 狀態只能往前走：已成團只能改為取消；未成團／取消後不能重新開啟
CREATE TRIGGER IF NOT EXISTS trg_group_status_flow
BEFORE UPDATE OF status ON group_invitation
FOR EACH ROW WHEN (OLD.status IN ('failed', 'cancelled') AND NEW.status <> OLD.status)
              OR (OLD.status = 'formed' AND NEW.status NOT IN ('formed', 'cancelled'))
BEGIN
    SELECT RAISE(ABORT, 'INVALID_GROUP_STATUS');
END;

-- 達到最低成團人數才可以改為已成團
CREATE TRIGGER IF NOT EXISTS trg_group_formed_requires_min
BEFORE UPDATE OF status ON group_invitation
FOR EACH ROW WHEN NEW.status = 'formed' AND OLD.status <> 'formed'
    AND (SELECT COUNT(*) FROM group_member m
         WHERE m.group_id = NEW.group_id AND m.member_status = 'joined') < NEW.min_members
BEGIN
    SELECT RAISE(ABORT, 'BELOW_MIN_MEMBERS');
END;

-- 揪團成員 ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS group_member (
    id             INTEGER PRIMARY KEY,
    group_id       INTEGER NOT NULL REFERENCES group_invitation(group_id),
    user_id        INTEGER NOT NULL REFERENCES users(user_id),
    joined_at      TEXT    NOT NULL,
    member_status  TEXT    NOT NULL DEFAULT 'joined' CHECK (member_status IN ('joined', 'left')),
    member_role    TEXT    NOT NULL DEFAULT 'member' CHECK (member_role IN ('organizer', 'member')),
    left_at        TEXT,
    -- 同一位使用者在同一個揪團只會有一筆成員資料（不能重複加入）
    UNIQUE (group_id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_member_user ON group_member(user_id, member_status);

-- 參與人數不能超過最高人數（新增或重新加入時檢查）
CREATE TRIGGER IF NOT EXISTS trg_member_max_insert
BEFORE INSERT ON group_member
FOR EACH ROW WHEN NEW.member_status = 'joined'
    AND (SELECT COUNT(*) FROM group_member m WHERE m.group_id = NEW.group_id AND m.member_status = 'joined')
        >= (SELECT max_members FROM group_invitation WHERE group_id = NEW.group_id)
BEGIN
    SELECT RAISE(ABORT, 'GROUP_FULL');
END;

CREATE TRIGGER IF NOT EXISTS trg_member_max_rejoin
BEFORE UPDATE OF member_status ON group_member
FOR EACH ROW WHEN NEW.member_status = 'joined' AND OLD.member_status <> 'joined'
    AND (SELECT COUNT(*) FROM group_member m WHERE m.group_id = NEW.group_id AND m.member_status = 'joined')
        >= (SELECT max_members FROM group_invitation WHERE group_id = NEW.group_id)
BEGIN
    SELECT RAISE(ABORT, 'GROUP_FULL');
END;

-- 只有招募中的揪團可以加入：已成團（成團即停止招募）、未成團、已取消都不能再加入
CREATE TRIGGER IF NOT EXISTS trg_member_group_open
BEFORE INSERT ON group_member
FOR EACH ROW WHEN NEW.member_status = 'joined'
    AND (SELECT status FROM group_invitation WHERE group_id = NEW.group_id) <> 'recruiting'
BEGIN
    SELECT RAISE(ABORT, 'GROUP_CLOSED');
END;

CREATE TRIGGER IF NOT EXISTS trg_member_group_open_rejoin
BEFORE UPDATE OF member_status ON group_member
FOR EACH ROW WHEN NEW.member_status = 'joined' AND OLD.member_status <> 'joined'
    AND (SELECT status FROM group_invitation WHERE group_id = NEW.group_id) <> 'recruiting'
BEGIN
    SELECT RAISE(ABORT, 'GROUP_CLOSED');
END;

-- 群組聊天室：每個揪團最多一個，且只有已成團、人數達標才能建立 ------------------
CREATE TABLE IF NOT EXISTS group_chat (
    chat_id     INTEGER PRIMARY KEY,
    group_id    INTEGER NOT NULL UNIQUE REFERENCES group_invitation(group_id),
    created_at  TEXT    NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_chat_requires_formed
BEFORE INSERT ON group_chat
FOR EACH ROW WHEN (SELECT status FROM group_invitation WHERE group_id = NEW.group_id) IS NOT 'formed'
    OR (SELECT COUNT(*) FROM group_member m WHERE m.group_id = NEW.group_id AND m.member_status = 'joined')
       < (SELECT min_members FROM group_invitation WHERE group_id = NEW.group_id)
BEGIN
    SELECT RAISE(ABORT, 'GROUP_NOT_FORMED');
END;

-- 聊天訊息（永久保留，不提供刪除） -------------------------------------------
CREATE TABLE IF NOT EXISTS chat_message (
    message_id  INTEGER PRIMARY KEY,
    chat_id     INTEGER NOT NULL REFERENCES group_chat(chat_id),
    sender_id   INTEGER NOT NULL REFERENCES users(user_id),
    content     TEXT    NOT NULL CHECK (length(trim(content)) BETWEEN 1 AND 1000),
    sent_at     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_message_chat ON chat_message(chat_id, message_id);

-- 只有群組成員可以發送訊息
CREATE TRIGGER IF NOT EXISTS trg_message_member_only
BEFORE INSERT ON chat_message
FOR EACH ROW WHEN NOT EXISTS (
    SELECT 1 FROM group_chat c JOIN group_member m ON m.group_id = c.group_id
    WHERE c.chat_id = NEW.chat_id AND m.user_id = NEW.sender_id AND m.member_status = 'joined')
BEGIN
    SELECT RAISE(ABORT, 'NOT_MEMBER');
END;
