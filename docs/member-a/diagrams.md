# 成員 A 報告圖表：ER 圖、座位狀態圖、換座循序圖

> 以下使用 Mermaid 繪製，GitHub 與 VS Code（安裝 Markdown Preview Mermaid Support）可直接顯示。
> 要放進書面報告時，可貼到 <https://mermaid.live> 匯出 PNG／SVG。
> 內容對應程式碼：[schema.sql](../../backend/app/schema.sql)、[services.py](../../backend/app/services.py)。

---

## 1. ER Diagram

```mermaid
erDiagram
    LIBRARY ||--o{ SEAT : "擁有"
    SEAT ||--o{ SEAT_SESSION : "被使用"
    USERS ||--o{ SEAT_SESSION : "使用"
    SEAT_SESSION ||--o{ REPORT : "被檢舉"
    USERS ||--o{ REPORT : "提出（reporter）"
    USERS ||--o{ REPORT : "覆核（reviewed_by）"
    SEAT_SESSION ||--o| VIOLATION : "產生"
    USERS ||--o{ VIOLATION : "違規"
    USERS ||--o{ NOTIFICATION : "收到"
    USERS ||--o{ AUTH_TOKEN : "登入"
    USERS ||--o{ ACTIVITY_LOG : "擁有者／執行者"
    SEAT_SESSION ||--o{ ACTIVITY_LOG : "紀錄"
    SEAT ||--o{ ACTIVITY_LOG : "紀錄"

    LIBRARY {
        int library_id PK
        text code UK "zhongzheng, daxian ..."
        text name UK
        int total_seats "啟用座位數"
        int layout_cols "座位圖欄數"
        int sort_order
    }
    SEAT {
        int seat_id PK
        int library_id FK
        text seat_no "UK(library_id, seat_no)"
        text qr_token UK
        text zone
        int pos_row "UK(library_id, pos_row, pos_col)"
        int pos_col
        int is_active "0/1"
    }
    USERS {
        int user_id PK
        text student_no UK
        text name
        text role "student / admin"
        text password_hash "PBKDF2"
        text auth_provider "local / nccu_sso"
        int violation_count "由觸發器維護"
        text created_at
    }
    SEAT_SESSION {
        int session_id PK
        int user_id FK "部分唯一：status<>'ended'"
        int seat_id FK "部分唯一：status<>'ended'"
        text status "occupied/away/flagged/ended"
        text started_at
        text away_since
        int overdue_notified
        text flagged_at
        text deadline
        text ended_at
        text end_reason "leave/switch/auto_release/admin_release"
    }
    REPORT {
        int report_id PK
        int session_id FK "UK(session_id, reporter_id)"
        int reporter_id FK "觸發器：不得等於 session 使用者"
        text created_at
        text status "pending/escalated/cleared/upheld/revoked/closed"
        int threshold_reached
        int reviewed_by FK
        text reviewed_at
        text review_action "confirm/revoke"
        text review_note
    }
    VIOLATION {
        int violation_id PK
        int session_id FK "UK：每筆 session 最多一次"
        int user_id FK
        text created_at
        text reason
        text revoked_at "撤銷不刪除"
        int revoked_by FK
    }
    NOTIFICATION {
        int notification_id PK
        int user_id FK
        text type
        text title
        text body
        text created_at
        text read_at
    }
    AUTH_TOKEN {
        text token_hash PK "SHA-256"
        int user_id FK
        text created_at
        text expires_at
    }
    ACTIVITY_LOG {
        int log_id PK
        int user_id FK "座位擁有者"
        int actor_id FK "執行者；NULL = 系統"
        int session_id FK
        int seat_id FK
        text action
        text detail
        text created_at
    }
```

### 資料庫限制一覽（圖上無法完整表達的部分）

| 限制 | 類型 | 保護的規則 |
|---|---|---|
| `ux_session_active_user`：`seat_session(user_id) WHERE status <> 'ended'` | 部分唯一索引 | 一人一席 |
| `ux_session_active_seat`：`seat_session(seat_id) WHERE status <> 'ended'` | 部分唯一索引 | 一座一人、併發入座只有一人成功 |
| `CHECK ((status = 'ended') = (ended_at IS NOT NULL))` | CHECK | 釋出座位時 session 必須結束 |
| `CHECK (status <> 'away' OR away_since IS NOT NULL)` 等 | CHECK | 暫離／待回座必有對應時間 |
| `trg_session_no_reopen` | 觸發器 | 已結束的 session 不可復活 |
| `UNIQUE (session_id, reporter_id)` | 唯一限制 | 每人只能檢舉同一筆 session 一次 |
| `trg_report_no_self_insert` / `_update` | 觸發器 | 不能檢舉自己 |
| `trg_violation_count_insert` / `_revoke` | 觸發器 | 違規次數只由違規紀錄推導 |
| `UNIQUE (library_id, seat_no)`、`UNIQUE (library_id, pos_row, pos_col)` | 唯一限制 | 同館座位編號與位置不重複 |

---

## 2. 座位狀態圖（State Diagram）

座位本身沒有狀態欄位：**座位狀態 = 該座位目前有效 session 的狀態**，沒有有效 session 即為空位。

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Available

    state "Available 空位" as Available
    state "Occupied 使用中" as Occupied
    state "Flagged 待回座" as Flagged
    state "Away 暫離中" as Away {
        state "保留中（未滿 30 分）" as Keep
        state "可被檢舉（已滿 30 分）" as Reportable
        [*] --> Keep
        Keep --> Reportable : 滿 30 分鐘<br/>排程通知使用者一次
        Reportable --> Reportable : 第 1 位學生檢舉<br/>非本人、未重複
    }

    Available --> Occupied : 入座 / QR 入座<br/>座位空著且使用者無其他座位<br/>或已確認換座
    Occupied --> Away : 暫離<br/>記錄 away_since
    Away --> Occupied : 返回座位<br/>本次檢舉改為 cleared
    Away --> Flagged : 第 2 位不同學生檢舉<br/>deadline = now + 15 分鐘
    Flagged --> Occupied : 15 分鐘內返回座位<br/>不記違規
    Flagged --> Away : 館員撤銷誤檢舉<br/>有效檢舉少於 2
    Occupied --> Available : 離座 / 換座 / 館員釋出
    Away --> Available : 離座 / 換座 / 館員釋出
    Flagged --> Available : 離座 / 換座 / 館員釋出<br/>或超過 deadline 由排程釋出（違規 +1）

    note right of Available
        「回到 Available」在資料庫中是
        session.status = 'ended'（不刪除），
        並記錄 ended_at 與 end_reason
    end note
```

### 狀態轉換表

| 目前狀態 | 事件 | 條件（後端檢查） | 下一狀態 | 副作用 |
|---|---|---|---|---|
| Available | 入座 | 使用者為學生；座位啟用；使用者無其他座位，或 `confirm_switch=true` | Occupied | 若換座：原 session 以 `switch` 結束；寫入 `sit` 紀錄 |
| Occupied | 暫離 | 本人 | Away | `away_since = now` |
| Away | 回座 | 本人 | Occupied | 清除 `away_since`；pending 檢舉 → cleared |
| Away（≥30 分） | 檢舉 | 非本人、未檢舉過、學生 | Away（1 人）／Flagged（2 人） | 達門檻：`flagged_at`、`deadline`、通知 |
| Flagged | 回座 | 本人且 `now < deadline` | Occupied | escalated 檢舉 → cleared |
| Flagged | 排程 | `now ≥ deadline` | Available（ended） | `auto_release`、新增 violation、通知 |
| Flagged | 館員撤銷 | 撤銷後有效檢舉 < 2 | Away | 清除 deadline、通知 |
| 任何使用中狀態 | 離座／館員釋出 | 本人／館員 | Available（ended） | 未結檢舉 → closed |

---

## 3. 換座循序圖（Sequence Diagram）

情境：學生 A 正在使用「中正圖書館 5 號」，在達賢圖書館點選「3 號」並確認入座。

```mermaid
sequenceDiagram
    autonumber
    actor A as 學生 A
    participant UI as 前端<br/>library.js / actions.js
    participant API as FastAPI<br/>POST /api/sessions
    participant SVC as services.sit()
    participant DB as SQLite

    A->>UI: 點選達賢 3 號 →「確認入座」
    UI->>API: POST /api/sessions {seat_id: 達賢3}
    API->>API: get_current_user()（由 cookie 權杖取得身分）
    API->>SVC: sit(user, seat_id)
    SVC->>DB: BEGIN IMMEDIATE（取得寫入鎖）
    SVC->>DB: sweep()：先處理已逾時的座位
    SVC->>DB: 查詢座位是否存在、是否有有效 session
    DB-->>SVC: 達賢 3 號空著
    SVC->>DB: 查詢使用者是否已有有效 session
    DB-->>SVC: 有：中正 5 號
    SVC->>DB: ROLLBACK
    SVC-->>API: ApiError 409 SWITCH_REQUIRED
    API-->>UI: 409 {code: SWITCH_REQUIRED, message, current_seat}
    UI->>A: 確認視窗「你目前已經在中正圖書館 5 號座位，<br/>是否要釋出原座位並改為使用達賢圖書館 3 號座位？」

    A->>UI: 「釋出原座位並換座」
    UI->>API: POST /api/sessions {seat_id: 達賢3, confirm_switch: true}
    API->>SVC: sit(user, seat_id, confirm_switch=True)
    SVC->>DB: BEGIN IMMEDIATE
    SVC->>DB: sweep()、重新檢查座位與使用者（狀態可能已改變）
    SVC->>DB: UPDATE 中正5 session SET status='ended', end_reason='switch'
    SVC->>DB: INSERT 新 session（達賢3, occupied）

    alt 新座位剛被別人搶走（唯一索引衝突）
        DB-->>SVC: IntegrityError
        SVC->>DB: ROLLBACK（中正 5 號的結束也一併取消）
        SVC-->>API: 409 SEAT_TAKEN
        API-->>UI: 409「此座位剛剛已被其他同學使用」
        UI->>A: 顯示錯誤；A 仍保有中正 5 號
    else 成功
        SVC->>DB: INSERT activity_log（switch、sit）
        SVC->>DB: state_version + 1、COMMIT
        SVC-->>API: {session_id, switched_from: 中正 5}
        API-->>UI: 201 Created
        UI->>A: 「已釋出中正 5 號，改為使用達賢 3 號」
        Note over DB,UI: 其他使用者的瀏覽器透過 /api/events (SSE)<br/>收到 state_version 變更，自動重新整理座位圖
    end
```

重點：

1. 兩次請求之間狀態可能改變（例如原座位被系統釋出），所以第二次請求會**重新檢查一次**，不沿用第一次的結果。
2. 「結束舊座位」與「建立新座位」在**同一個交易**中，不會出現「舊的釋出了、新的沒拿到」的中間狀態。
3. 即使後端檢查有漏洞，資料庫的部分唯一索引仍保證一人最多一筆有效 session。
