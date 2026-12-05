# 三人分工細節

> 目前原型已經完成核心功能（見 [ARCHITECTURE.md](ARCHITECTURE.md)、[TESTING.md](TESTING.md)）。
> 接下來的工作重點是：**每個人徹底理解並接手自己負責的部分 → 補完尚未完成的項目 → 維護測試 → 產出報告與展示內容**。
> 期末時每個人都必須能獨立向老師解釋自己負責的程式與設計決策。

標示說明：🔴 必做　🟡 建議做　⚪ 加分（時間足夠再做）

---

## 成員 A：資料庫與核心座位邏輯

**角色定位**：系統的「規則守門員」。負責所有座位狀態的正確性與資料一致性，確保一人一席、併發搶位、逾時釋出在任何情況下都不會出錯。

### 負責檔案

| 檔案 | 內容 |
|---|---|
| `backend/app/schema.sql` | 所有資料表、唯一索引、CHECK、觸發器 |
| `backend/app/db.py` | 連線、`transaction()`（BEGIN IMMEDIATE） |
| `backend/app/seed.py` | 示範資料 |
| `backend/app/clock.py` | 後端時鐘 |
| `backend/app/services.py` | **座位部分**：`sit`、`go_away`、`return_to_seat`、`leave`、`_end_session`、`sweep`、`run_sweep`、`library_summaries`、`seats_for_library`、`describe_session` |
| `backend/app/routers/sessions.py`、`routers/libraries.py` | 入座／暫離／回座／離座、館別與座位 API |
| `backend/app/main.py` | 背景排程 `scheduler_loop`、啟動流程 |

### 1. 理解與接手（第 1 週）

- 🔴 讀懂 `schema.sql` 每一個限制的用途，能回答：
  - 為什麼一人一席要用「部分唯一索引」（`WHERE status <> 'ended'`），而不是一般的 UNIQUE？
  - `trg_session_no_reopen` 防止什麼情況？
  - `CHECK ((status = 'ended') = (ended_at IS NOT NULL))` 保證了什麼？
- 🔴 讀懂 `db.transaction()`：說明 `BEGIN IMMEDIATE` 和一般 `BEGIN` 的差別，以及為什麼它能防止兩人同時搶位。
- 🔴 讀懂 `services.sit()` 的換座流程：為什麼新座位被搶走時，原座位不會被釋出（整筆交易回滾）。
- 🔴 讀懂 `sweep()`：為什麼每個寫入動作開頭都先呼叫 `sweep()`，以及為什麼它只標記超時、不自動釋出座位。
- 🔴 本機執行 `python -m pytest -v`，逐一閱讀 T1、T6、T7、T8 的測試程式。

### 2. 待完成／強化工作

| 優先 | 工作 | 驗收標準 |
|---|---|---|
| 🔴 ✅ | **座位配置匯入工具**（已完成，見 [member-a](member-a/README.md)）：寫一支 `python -m app.import_seats seats.csv`，可從 CSV（館別、座位編號、區域、列、欄）匯入或更新座位，取代目前的示範排列 | 提供一份範例 CSV；匯入後座位圖正確顯示；座位編號重複時報錯且不寫入任何資料 |
| 🔴 ✅ | **正式環境 QR token**（已完成）：seed 目前用固定亂數種子產生 token（方便測試）。新增指令 `python -m app.seed --regen-qr`，以 `secrets` 重新產生所有 token | 執行後每個 token 不同且不可預測；舊 token 掃描回傳 404 |
| 🟡 | **停用座位**：`seat.is_active` 欄位已存在但沒有操作介面。新增館員 API `POST /api/admin/seats/:id/active`（啟用／停用，例如座位損壞） | 停用的座位不出現在座位圖、不能入座；有人使用中的座位不可停用（回傳 409） |
| 🟡 | **資料庫備份說明**：在 README 補上 SQLite 備份與還原步驟（`sqlite3 seats.db ".backup ..."`） | 實際操作一次備份與還原 |
| ⚪ | **PostgreSQL 版本**：評估把 `db.py` 改成可切換 PostgreSQL，觸發器改寫為 PL/pgSQL | 寫成評估文件即可，不一定要實作 |
| ⚪ | **壓力測試**：寫一支腳本讓 50 個帳號同時搶 10 個座位，驗證最後每個座位最多一人、每人最多一席 | 結果寫入 TESTING.md |

### 3. 負責的測試

- 🔴 維護 `tests/test_acceptance.py` 中：T1、T1b、T1c、T6、T7、T8、T8b、`test_away_timer_is_server_side_and_survives_reload`、`test_leave_and_return_flows`、`test_libraries_are_isolated`、`test_qr_sit`。
- 🔴 上面每一項新功能都要補測試（例如匯入 CSV 時座位編號重複、停用座位後入座失敗）。✅ 已完成：[test_member_a.py](../backend/tests/test_member_a.py)

### 4. 報告產出

- 🔴 ✅ **ER Diagram**（含所有資料表、PK/FK、唯一限制標註）。→ [diagrams.md](member-a/diagrams.md)
- 🔴 **座位狀態圖（State Diagram）**：Available → Occupied → Away（暫離中／可檢舉）→ Ended 的所有轉換與觸發條件。✅ → [diagrams.md](member-a/diagrams.md)
- 🔴 **循序圖（Sequence Diagram）**：「換座」流程（前端 → API → services → DB，含 409 SWITCH_REQUIRED 與確認後重送）。✅ → [diagrams.md](member-a/diagrams.md)
- 🟡 資料字典（每個欄位的型別、意義、限制）。

### 5. 展示時負責

README「課堂展示流程」第 1、2 步（一人一席、暫離倒數），以及說明「兩人同時搶位只有一人成功」的設計。

---

## 成員 B：學生端前端與個人檔案

**角色定位**：系統的「使用者體驗負責人」。負責學生會接觸到的每一個畫面，確保手機上好用、狀態一眼看得懂、所有按鈕都真的有作用。

### 負責檔案

| 檔案 | 內容 |
|---|---|
| `frontend/index.html`、`frontend/css/style.css` | 版面、顏色 token、深色模式、RWD |
| `frontend/js/app.js` | 路由、導覽列、右上角下拉選單、SSE 即時更新 |
| `frontend/js/api.js`、`ui.js`、`actions.js`、`components.js` | API 呼叫、倒數計時、Modal、Toast、座位操作 |
| `frontend/js/views/login.js` | 登入頁 |
| `frontend/js/views/dashboard.js` | 首頁 |
| `frontend/js/views/library.js` | 館別切換、座位圖、座位詳細視窗 |
| `frontend/js/views/qr.js` | QR 入座頁 |
| `frontend/js/views/profile.js` | 個人檔案（總覽、我的座位、操作紀錄、檢舉紀錄、違規紀錄、通知） |

### 1. 理解與接手（第 1 週）

- 🔴 讀懂 `app.js` 的路由與登入檢查：未登入時如何記住原本要去的頁面（QR 掃碼後登入要回到原座位）。
- 🔴 讀懂倒數計時（`ui.js` 的 `countdown()`、`startTicker()`）：剩餘秒數由後端提供，前端只負責每秒遞減；歸零時重新向後端同步。能解釋為什麼「重新整理後倒數不會歸零」。
- 🔴 讀懂 `actions.js` 的 `sitDown()`：收到 `409 SWITCH_REQUIRED` 時如何跳出換座確認並重送 `confirm_switch: true`。
- 🔴 讀懂 `library.js` 中依座位狀態決定顯示哪些按鈕的邏輯（`fillModal()`），確認「自己的座位不會出現檢舉按鈕」。
- 🔴 用手機（真機）實際操作一次完整流程。

### 2. 待完成／強化工作

| 優先 | 工作 | 驗收標準 |
|---|---|---|
| 🔴 | **真機測試與修正**：至少在 iPhone Safari 與 Android Chrome 各測一次所有頁面 | 列出問題清單並修正；結果寫入 TESTING.md |
| 🔴 | **相機掃描 QR Code**：目前「QR 入座」是開啟連結；新增「掃描 QR Code」按鈕，用手機相機掃描（可用瀏覽器 `BarcodeDetector` 或 CDN 函式庫，例如 `html5-qrcode`），掃到後導向 `#/seat/qr/<token>` | 手機上可掃描館員後台產生的 QR Code 並完成入座；不支援的瀏覽器顯示替代說明 |
| 🔴 | **無障礙檢查**：所有按鈕可用鍵盤操作、座位圖有 `aria-label`、色彩對比足夠 | 用瀏覽器 Lighthouse 跑 Accessibility，分數 ≥ 90 |
| 🟡 | **首頁「推薦空位」**：依空位比例推薦一間圖書館，一鍵前往 | 推薦結果與實際空位數一致 |
| 🟡 | **座位圖搜尋**：輸入座位編號直接定位並開啟詳細視窗 | 輸入不存在的編號有提示 |
| 🟡 | **淺色／深色模式切換按鈕**：CSS 已支援 `data-theme`，加一個切換按鈕並記住使用者選擇 | 重新整理後仍維持選擇 |
| ⚪ | **PWA**：加入 `manifest.json`，可加到手機主畫面 | 可從主畫面開啟 |

### 3. 負責的測試

- 🔴 維護 TESTING.md 的「前端走查」與「人工測試清單」，每次大改版後重跑一次並更新結果。
- 🔴 撰寫**前端測試案例表**：每個頁面、每個按鈕的預期行為（例如「暫離中的自己的座位 → 顯示『返回座位』『離座』，不顯示『檢舉』」）。
- 🟡 確認所有錯誤碼在畫面上都有對應的中文訊息（401、403、404、409、422）。

### 4. 報告產出

- 🔴 **Use Case Diagram（學生端）**：查看座位、入座、QR 入座、換座、暫離、回座、離座、檢舉、查看個人檔案、查看通知。
- 🔴 **畫面流程圖（Screen Flow）**：登入 → 首頁 → 座位頁 → 座位視窗 → 各種確認視窗 → 個人檔案。
- 🔴 **UI 設計說明**：狀態顏色的選擇理由（顏色＋文字＋邊框樣式，色盲也能分辨）、手機優先設計、底部抽屜式視窗。
- 🟡 各頁面截圖（手機版與桌機版）。

### 5. 展示時負責

README「課堂展示流程」第 3、5、6 步的學生端畫面（未超時不可檢舉、收到檢舉通知、期限內回座），以及手機版展示。

---

## 成員 C：檢舉系統、館員後台與品質保證

**角色定位**：系統的「秩序與品質負責人」。負責檢舉規則、館員管理功能、權限安全，並統籌測試文件與最終交付。

### 負責檔案

| 檔案 | 內容 |
|---|---|
| `backend/app/services.py` | **檢舉與館員部分**：`file_report`、`admin_release`、`admin_review`、`notify`、`log_action` |
| `backend/app/routers/reports.py`、`routers/admin.py`、`routers/me.py`、`routers/auth.py`、`routers/dev.py`、`routers/events.py` | 檢舉、館員、個人資料、登入、示範工具、即時更新 API |
| `backend/app/deps.py`、`security.py` | 登入驗證、管理員權限、密碼雜湊 |
| `frontend/js/views/admin.js` | 館員後台（座位管理、檢舉管理、統計報表、操作紀錄） |
| `backend/tests/`、`docs/`、`README.md` | 測試與文件 |

### 1. 理解與接手（第 1 週）

- 🔴 讀懂 `file_report()` 的檢查順序：不存在 → 自我檢舉 → 重複檢舉 → 非暫離 → 未超時 → 已有人檢舉。能解釋為什麼「自我檢舉」要最先判斷。
- 🔴 讀懂檢舉流程：1 人檢舉即通知館員（`notify_admins`），座位不變；同一座位同時只有一筆 pending 檢舉。
- 🔴 讀懂 `admin_review()`：確認（收走物品 → 釋出 + 違規）與撤銷的兩種情況：座位仍暫離（不釋出）、已確認釋出（撤銷違規）。
- 🔴 讀懂權限：`get_current_user()` 如何從 cookie／Bearer 權杖取得身分，為什麼 API 完全不接受前端傳入的 `user_id`。
- 🔴 讀懂違規次數由觸發器維護（`trg_violation_count_insert`／`_revoke`），前端無法修改。

### 2. 待完成／強化工作

| 優先 | 工作 | 驗收標準 |
|---|---|---|
| 🔴 | **政大 SSO 串接規劃**：調查學校 SSO 的串接方式（OAuth2／CAS／SAML），寫成設計文件：登入流程、要申請的資料、`/api/auth/sso/nccu` 回呼如何對應 `users.auth_provider = 'nccu_sso'` | 設計文件完成；若學校無法提供測試環境，在文件中說明 |
| 🔴 | **登入失敗次數限制**：同一學號連續輸錯 5 次密碼，鎖定 5 分鐘 | 有測試；鎖定期間回傳 429 |
| 🔴 | **報表匯出**：館員後台可將「檢舉紀錄」與「統計報表」匯出為 CSV（新增 `GET /api/admin/reports.csv` 等） | 匯出檔用 Excel 開啟中文不亂碼（UTF-8 BOM） |
| 🟡 | **統計報表日期區間**：統計 API 已支援 `days` 參數，前端加上「近 7 天／30 天」切換 | 切換後圖表與數字正確更新 |
| 🟡 | **檢舉理由**：檢舉時可選填原因（例如「只有書包」「無人超過 1 小時」），館員覆核時可看到 | 新增欄位需同步更新 schema、API、前端與測試 |
| 🟡 | **違規累積處分規則**：例如累積 3 次違規停權 7 天不能入座（需先與組員和老師確認規則） | 規則寫入 README；停權期間入座回傳 403 |
| ⚪ | **Email 通知**：座位被檢舉時寄信給學生（可先用開發用 SMTP 測試） | 原型可選做 |

### 3. 負責的測試

- 🔴 維護 `tests/test_acceptance.py` 中：T2～T5、T9、T10 系列、`test_admin_*`、`test_cannot_operate_other_users_session`、`test_login_and_password_storage`、`test_logout_invalidates_token`、`test_statistics`、`test_dev_fast_forward`。
- 🔴 **統籌 TESTING.md**：每次合併後更新測試結果；期末整理成「測試報告」（測試項目、預期、實際、通過率）。目標：核心流程通過率 ≥ 95%，一人一席與禁止自我檢舉 0 嚴重缺陷。
- 🔴 **安全性檢查清單**：學生呼叫館員 API、修改他人座位、竄改 request 中的 session_id 檢舉自己、未登入呼叫 API —— 每項都要有測試證明被擋下。

### 4. 報告產出

- 🔴 **Use Case Diagram（館員端）**：查看座位、手動釋出、覆核檢舉、撤銷誤檢舉、查看統計、查看操作紀錄。
- 🔴 **循序圖**：「暫離超時 → 學生檢舉 → 通知館員 → 館員收走物品確認 → 釋出」完整流程（含背景排程）。
- 🔴 **活動圖（Activity Diagram）**：檢舉 API 的判斷流程（各種錯誤碼的分支）。
- 🔴 **測試報告**與 **README 最終版**（安裝、啟動、部署、測試帳號、已知限制）。

### 5. 展示時負責

README「課堂展示流程」第 4、5、7、8 步（館員快轉、檢舉通知館員、館員確認或撤銷、統計報表），以及展示「錯誤情境」（自我檢舉 403、重複檢舉 409、未超時 422）。

---

## 共同事項

### 時程建議（4 週）

| 週 | A | B | C | 共同 |
|---|---|---|---|---|
| 1 | 讀懂資料庫與核心邏輯 | 讀懂前端架構、真機測試 | 讀懂檢舉與權限、SSO 調查 | 每人完成「理解與接手」並互相講解 10 分鐘 |
| 2 | 座位 CSV 匯入、QR token 重新產生 | 相機掃描 QR、無障礙修正 | 登入失敗鎖定、CSV 匯出 | 第一次整合，全員走一次展示流程 |
| 3 | 停用座位、🟡項目 | 🟡項目 | 🟡項目、測試報告初稿 | 第二次整合；各自畫完負責的 UML 圖 |
| 4 | 修 bug、資料字典 | 截圖、UI 說明 | 測試報告、README 定稿 | 彩排展示、凍結 `main` |

### 介面約定（避免互相卡住）

- **API 格式是 A、C 與 B 之間的合約**。要新增或修改 API 時：先在群組貼出「路徑、輸入、輸出、錯誤碼」→ 更新 README 的 API 表 → 再實作。B 可以先用假資料做畫面。
- **錯誤格式固定**為 `{"error": {"code", "message"}}`，`message` 一律是可以直接顯示給使用者的中文。
- **時間一律由後端計算**，前端不可自行判斷「是否超過 60 分鐘」，只能顯示後端給的 `is_overdue`、`*_remaining_seconds`。

### 容易衝突的共用檔案

| 檔案 | 主要負責人 | 規則 |
|---|---|---|
| `schema.sql` | A | 其他人要加欄位，先告知 A，由 A 修改並更新 seed |
| `services.py` | A（座位）／C（檢舉、館員） | 只改自己負責的函式；共用函式（`_end_session`、`log_action`、`notify`）修改前先討論 |
| `style.css` | B | 其他人新增樣式請加在檔案最後並註明區塊 |
| `ui.js` | B | 新增共用元件前先問 B 是否已有類似功能 |

### Git 流程

1. 從最新的 `main` 開分支：`feature/<人名>-<功能>`，例如 `feature/a-csv-import`。
2. 小步提交，commit 訊息寫清楚做了什麼。
3. 開 Pull Request，**至少一位其他組員 review** 後才能合併。
4. 合併前必須在本機執行 `python -m pytest` 全部通過，並手動走過受影響的頁面。
5. 不要直接 push 到 `main`；不要 commit `backend/data/` 的資料庫檔。

### 每位成員期末都要能回答

- 一人一席如何同時在後端與資料庫保證？
- 為什麼暫離倒數重新整理後不會歸零？
- 為什麼使用者改前端程式碼也不能檢舉自己？
- 沒有人開網頁時，逾時座位如何被釋出？
