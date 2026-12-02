# 系統架構與分工

## 1. 技術選擇與理由

| 層 | 技術 | 理由 |
|---|---|---|
| 後端 | Python 3.11 + FastAPI | 開發環境已具備；自動產生 API 文件（`/docs`）；Pydantic 驗證輸入 |
| 資料庫 | SQLite（標準函式庫 `sqlite3`） | 零安裝、單一檔案、支援部分唯一索引與觸發器，足以在資料庫層保護核心規則 |
| 前端 | 原生 HTML/CSS/JS（ES Modules） | 開發環境沒有 Node.js；不需 build，三人都能直接修改 |
| 即時更新 | SSE + 20 秒定時同步備援 | 單向推播即可滿足需求，比 WebSocket 簡單 |
| 排程 | FastAPI lifespan 背景工作 | 每 5 秒處理逾時，不依賴使用者開網頁 |

```
瀏覽器（手機／桌機）
  │  HTTPS（HttpOnly cookie）
  ▼
FastAPI ── routers（驗證、權限、輸入格式）
   │          │
   │          ▼
   │      services.py（商業規則；所有寫入都在 BEGIN IMMEDIATE 交易內，動作前先 sweep）
   │          │
   ▼          ▼
背景排程 ──► SQLite（唯一索引、CHECK、觸發器 = 最後防線）
   │
   └─ 每次寫入遞增 state_version ──► /api/events (SSE) ──► 所有瀏覽器重新抓資料
```

## 2. 核心規則的「雙層保護」

| 規則 | 後端邏輯（services.py） | 資料庫限制（schema.sql） |
|---|---|---|
| 一人一席 | 入座前檢查使用者是否已有座位，需 `confirm_switch` 才換座；整筆交易，新座位被搶就回滾 | `ux_session_active_user`：`user_id` 在 `status <> 'ended'` 的部分唯一索引 |
| 同一座位不可兩人使用 | 入座前檢查座位是否有人 | `ux_session_active_seat` 部分唯一索引；併發時 INSERT 失敗 → `409 SEAT_TAKEN` |
| 禁止自我檢舉 | `403 SELF_REPORT`；前端隱藏按鈕（`can_report=false`） | 觸發器 `trg_report_no_self_insert` / `_update` |
| 每人只能檢舉一次 | `409 DUPLICATE_REPORT` | `UNIQUE (session_id, reporter_id)` |
| 釋出必須結束 session | 所有釋出路徑都經過 `_end_session()` | `CHECK ((status='ended') = (ended_at IS NOT NULL))`；`trg_session_no_reopen` |
| 違規次數由資料推導 | 只新增／撤銷 `violation` 紀錄 | 觸發器自動維護 `users.violation_count` |
| 時間判斷 | 全部使用後端 `clock.now()`；API 回傳剩餘秒數 | — |
| 不信任前端 user_id | 身分只來自登入權杖 | 權杖只存 SHA-256 雜湊 |

併發：`BEGIN IMMEDIATE` 在交易一開始就取得寫入鎖，所有「讀取→檢查→寫入」在同一把鎖內完成；部分唯一索引是最後防線。測試 T8 以兩條執行緒同時搶同一座位，重複 5 次，每次只有一人成功。

## 3. 狀態機

```
              入座                 暫離                 30 分鐘後（可被檢舉）
 Available ─────────► Occupied ─────────► Away ─────────────────────────────┐
     ▲                  ▲   ▲               │ 回座                          │
     │                  │   └───────────────┘                               │ 第 2 位不同學生檢舉
     │                  │ 15 分鐘內回座（檢舉 → cleared，不記違規）           ▼
     │                  └──────────────────────────────────────────── Flagged
     │  離座／換座／館員釋出（任何狀態）                                      │
     ├───────────────────────────────────────────────────────────────────── │
     │  15 分鐘未回座：系統自動釋出 + violation（檢舉 → upheld）              │
     └──────────────────────────────────────────────────────────────────────┘
 館員撤銷誤檢舉：有效檢舉 < 2 → Flagged 回到 Away；若已自動釋出 → 撤銷該次違規
```

檢舉狀態：`pending`（未達門檻）→ `escalated`（達門檻）→ `cleared`（回座）／`upheld`（逾時釋出）／`closed`（使用者離座）／`revoked`（館員撤銷）。歷史紀錄一律保留，只改狀態。

## 4. 資料庫設計（ER）

```
LIBRARY 1 ─── * SEAT 1 ─── * SEAT_SESSION * ─── 1 USERS
                                  │ 1                │ 1
                                  ├── * REPORT * ────┘ (reporter_id)
                                  └── 0..1 VIOLATION
USERS 1 ─── * NOTIFICATION
USERS 1 ─── * AUTH_TOKEN
ACTIVITY_LOG（user_id=座位擁有者, actor_id=執行者, session_id, seat_id）
APP_META（state_version：即時更新用）
```

完整欄位見 [backend/app/schema.sql](../backend/app/schema.sql)。和企畫書的差異：

- `USER` 命名為 `users`（`USER` 是 SQL 保留字）；新增 `password_hash`、`auth_provider`（預留 SSO）。
- `LIBRARY` 新增 `code`、`layout_cols`、`sort_order`；`SEAT` 新增 `zone`、`pos_row`、`pos_col`、`is_active`，方便日後換成實際平面圖。
- `SEAT_SESSION` 新增 `overdue_notified`（暫離超時通知只發一次）、`end_reason`。
- `REPORT` 新增 `threshold_reached` 與覆核欄位（`reviewed_by`、`reviewed_at`、`review_action`、`review_note`）。
- `VIOLATION` 新增 `revoked_at`、`revoked_by`：撤銷不刪除。
- 另建 `activity_log`（操作紀錄）、`notification`（站內通知）、`auth_token`、`app_meta`。

## 5. 三人分工建議

以「垂直切分」為主，每人負責從資料庫到畫面的一塊功能，減少互相等待；共用檔案（`schema.sql`、`services.py`、`style.css`）修改前先在群組說一聲。

| 成員 | 負責範圍 | 主要檔案 | 驗收重點 |
|---|---|---|---|
| **A：資料庫與核心座位邏輯** | 資料表與限制、Seed、入座／換座／暫離／回座／離座、排程、併發 | `schema.sql`、`db.py`、`seed.py`、`services.py`（座位部分）、`routers/sessions.py`、`routers/libraries.py`、`main.py` | T1、T6、T7、T8 |
| **B：學生端前端與個人檔案** | 登入頁、首頁、五館切換、座位圖、座位操作視窗、QR 入座、個人檔案、RWD | `frontend/js/views/{login,dashboard,library,qr,profile}.js`、`components.js`、`actions.js`、`style.css` | 手機版、重新整理資料保留、倒數正確、無假按鈕 |
| **C：檢舉系統、館員後台與測試文件** | 檢舉規則、通知、館員覆核／撤銷、統計報表、權限、測試與 README | `services.py`（檢舉／館員部分）、`routers/{reports,admin,me,auth}.py`、`views/admin.js`、`tests/`、`docs/` | T2、T3、T4、T5、T9、T10 |

建議流程：

1. 每人一個 feature branch（例如 `feature/seat-core`、`feature/student-ui`、`feature/admin-report`），透過 Pull Request 合併到 `main`，至少一位組員 review。
2. 合併前必須 `python -m pytest` 全部通過。
3. API 介面以本文件與 `/docs` 為準；要改回傳格式時先更新 README 的 API 表。
4. 每週整合一次，用 README 的「課堂展示流程」從頭走一遍。

## 6. 開發步驟（已完成狀態）

| Phase | 內容 | 狀態 |
|---|---|---|
| 1 | 環境檢查與架構規劃 | 完成（無既有程式碼；無 Node.js → 採用無 build 前端） |
| 2 | 資料庫、限制、Seed | 完成 |
| 3 | 後端 API、排程、管理員 API | 完成 |
| 4 | 前端各頁面 | 完成 |
| 5 | 前後端整合、錯誤處理、載入狀態、即時更新 | 完成 |
| 6 | 測試 T1～T10 與修正、文件 | 完成（49 項自動化測試通過；前端以無頭瀏覽器走查） |
