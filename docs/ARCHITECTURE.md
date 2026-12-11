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
| 管理員端與學生端權限分開 | `require_staff` 只接受 `scope='staff'`；`get_current_user` 只接受 `scope='user'` | `auth_token.scope` |
| 檢舉不直接釋出、釋出只執行一次 | 管理員端二次確認（`confirm: true`）後，`_confirm_and_release()` 在同一交易內更新檢舉與座位紀錄；條件式 UPDATE 防止重複 | `trg_report_release_once`（`released_at` 寫入後不可再改） |

併發：`BEGIN IMMEDIATE` 在交易一開始就取得寫入鎖，所有「讀取→檢查→寫入」在同一把鎖內完成；部分唯一索引是最後防線。測試 T8 以兩條執行緒同時搶同一座位，重複 5 次，每次只有一人成功。

## 3. 狀態機

```
              入座                 暫離                     滿 60 分鐘
 Available ─────────► Occupied ─────────► Away：暫離中 ─────────────► Away：可檢舉
     ▲                  ▲   ▲               │ 回座                       │  │
     │                  │   └───────────────┘                            │  │ 1 位學生檢舉
     │                  │   回座（館員確認前；檢舉 → cleared，不記違規）   │  ▼ → 通知館員
     │                  └────────────────────────────────────────────────┘  （座位不變）
     │  離座／換座／館員手動釋出（任何狀態）                                    │
     ├──────────────────────────────────────────────────────────────────────  │
     │  館員到場收走物品 →「確認檢舉」：釋出 + violation（檢舉 → upheld）        │
     └─────────────────────────────────────────────────────────────────────────┘
 館員撤銷誤檢舉：座位維持暫離（其他同學可重新檢舉）；若已確認釋出 → 撤銷該次違規
```

資料庫中的座位狀態只有 `occupied`、`away`、`ended`；「可檢舉」= `away` 且 `away_since` 超過 60 分鐘，由後端即時計算（`is_overdue`），不另存狀態。系統**不會自動釋出**座位，釋出一律由館員確認。

檢舉狀態：`pending`（已通知館員，等待處理）→ `cleared`（館員確認前回座）／`upheld`（館員確認並釋出）／`closed`（使用者離座）／`revoked`（館員撤銷）。同一筆座位紀錄同時只會有一筆 `pending` 檢舉。歷史紀錄一律保留，只改狀態。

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

### 討論室揪團

```
LIBRARY 1 ─── * DISCUSSION_ROOM 1 ─── * ROOM_BOOKING（mock_external 測試資料／group 成團後的申請）
                     │ 1                       │ 0..1
                     └── * GROUP_INVITATION 1 ─┘
USERS 1 ─── * GROUP_INVITATION（organizer）       GROUP_INVITATION 1 ─── * GROUP_MEMBER * ─── 1 USERS
GROUP_INVITATION 1 ─── 0..1 GROUP_CHAT 1 ─── * CHAT_MESSAGE * ─── 1 USERS（sender）
```

狀態：`recruiting`（招募中）→ `formed`（達最低人數，於加入當下自動成團並停止招募，不再接受加入、從揪團大廳消失）／`failed`（截止仍未達標，由排程處理）／`cancelled`（發起人取消）。「已結束」由 `ends_at` 推導，資料不刪除。
場地：成團後建立 `room_booking`，狀態 `pending`（已成團，待確認場地預約）→ 館員 `confirmed`／`failed`。**成團不等於預約成功。**

| 規則 | 後端邏輯（group_services.py） | 資料庫限制（schema.sql） |
|---|---|---|
| 不能重複加入 | `409 ALREADY_JOINED` | `UNIQUE (group_id, user_id)` |
| 不超過最高人數 | `409 GROUP_FULL` | 觸發器 `trg_member_max_insert` / `_rejoin` |
| 最低成團人數 ≥ 討論室最低報到人數（借用要點） | `422 ROOM_MIN_PEOPLE`；系統推薦只挑符合的討論室 | `discussion_room.min_people`、`trg_group_room_min_people` |
| 達最低人數才成團、建群 | 加入交易內判斷人數後才成團 | `trg_group_formed_requires_min`、`trg_chat_requires_formed` |
| 每個揪團一個群組 | — | `group_chat.group_id UNIQUE` |
| 討論室不重複預約 | 發起前檢查、成團時再確認 | `trg_booking_no_overlap_*`、`trg_group_room_conflict` |
| 只有成員能聊天 | `403 NOT_MEMBER` | `trg_message_member_only` |
| 狀態不可倒退 | — | `trg_group_status_flow` |

排程（`main.scheduler_loop` 每 5 秒）另外執行 `group_services.run_group_sweep()`：截止未成團、截止前 60 分鐘提醒、活動前 60 分鐘提醒；所有揪團動作執行前也會先 sweep。
`notification` 新增可為 NULL 的 `link` 欄位（`db._migrate()` 會替既有資料庫補上），通知可直接連到揪團頁面。

完整欄位見 [backend/app/schema.sql](../backend/app/schema.sql)。和企畫書的差異：

- `USER` 命名為 `users`（`USER` 是 SQL 保留字）；新增 `password_hash`、`auth_provider`（預留 SSO）。
- `LIBRARY` 新增 `code`、`layout_cols`、`sort_order`；`SEAT` 新增 `zone`、`pos_row`、`pos_col`、`is_active`，方便日後換成實際平面圖。
- `SEAT_SESSION` 新增 `overdue_notified`（暫離超時通知只發一次）、`end_reason`。
- `REPORT` 新增 `threshold_reached` 與覆核欄位（`reviewed_by`、`reviewed_at`、`review_action`、`review_note`）。
- `VIOLATION` 新增 `revoked_at`、`revoked_by`：撤銷不刪除。
- 另建 `activity_log`（操作紀錄）、`notification`（站內通知）、`auth_token`、`app_meta`。
- 圖書館管理員端：`REPORT` 新增 `reporter_note`、`processing_started_at`、`processing_by`、`released_at`；`SEAT` 新增 `floor`；`auth_token` 新增 `scope`（`user`／`staff`）。案件狀態由 `report.status` 與 `processing_started_at` 推導（待處理／處理中／已釋出／已結束）。

## 5. 三人分工建議

以「垂直切分」為主，每人負責從資料庫到畫面的一塊功能，減少互相等待；共用檔案（`schema.sql`、`services.py`、`style.css`）修改前先在群組說一聲。

| 成員 | 負責範圍 | 主要檔案 | 驗收重點 |
|---|---|---|---|
| **A：資料庫與核心座位邏輯** | 資料表與限制、Seed、入座／換座／暫離／回座／離座、排程、併發 | `schema.sql`、`db.py`、`seed.py`、`services.py`（座位部分）、`routers/sessions.py`、`routers/libraries.py`、`main.py` | T1、T6、T7、T8 |
| **B：學生端前端與個人檔案** | 登入頁、首頁、五館切換、座位圖、座位操作視窗、QR 入座、個人檔案、RWD | `frontend/js/views/{login,dashboard,library,qr,profile}.js`、`components.js`、`actions.js`、`style.css` | 手機版、重新整理資料保留、倒數正確、無假按鈕 |
| **C：檢舉系統、館員後台與測試文件** | 檢舉規則、通知、館員覆核／撤銷、統計報表、權限、測試與 README | `services.py`（檢舉／館員部分）、`routers/{reports,admin,me,auth}.py`、`views/admin.js`、`tests/`、`docs/` | T2、T3、T4、T5、T9、T10 |

**每個人的詳細工作項目、待完成清單、負責的測試、報告產出、4 週時程與 Git 流程，請見 [TEAM.md](TEAM.md)。**

## 6. 開發步驟（已完成狀態）

| Phase | 內容 | 狀態 |
|---|---|---|
| 1 | 環境檢查與架構規劃 | 完成（無既有程式碼；無 Node.js → 採用無 build 前端） |
| 2 | 資料庫、限制、Seed | 完成 |
| 3 | 後端 API、排程、管理員 API | 完成 |
| 4 | 前端各頁面 | 完成 |
| 5 | 前後端整合、錯誤處理、載入狀態、即時更新 | 完成 |
| 6 | 測試 T1～T10 與修正、文件 | 完成（70 項自動化測試通過；前端以無頭瀏覽器走查） |
