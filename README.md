# 政大圖書館座位共享與反佔位系統

國立政治大學五間圖書館（中正、達賢、商學院、法學院、綜院）的座位即時查詢、入座登記、暫離計時、超時檢舉與館員到場處理系統，以及**討論室揪團**（找同學一起租借討論室、自動成團、群組聊天室）。

- 後端：Python 3.11 + FastAPI，SQLite 關聯式資料庫（以交易與資料庫限制保護核心規則）
- 前端：原生 HTML / CSS / JavaScript（ES Modules，**不需要 Node.js、不需要 build**），由後端同一個服務提供
- 即時更新：Server-Sent Events，另有每 20 秒定時同步作為備援
- 排程：後端背景工作每 5 秒檢查一次暫離超時的座位（標記為可檢舉並通知使用者），不依賴使用者開啟網頁

> 五館（中正 2F～4F、達賢 2F～7F、商學院、法學院 2F、綜院 B1～2F）的座位圖都依實際平面配置圖重繪（簡易示意圖，可點選座位）；空位、使用中等狀態為示範資料。
>
> ⚠️ 從舊版更新後請執行一次 `python -m app.seed --reset`：舊資料庫的座位對不上平面圖時，座位頁會自動改用方格圖並提示重建。

---

## 快速開始

需求：Python 3.11 以上。

```bash
cd backend
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

開啟 <http://127.0.0.1:8000>。第一次啟動時若資料庫是空的，會自動建立示範資料。

API 文件（Swagger）：<http://127.0.0.1:8000/docs>

### 重建示範資料

```bash
cd backend
python -m app.seed --reset
```

### 座位配置匯入與 QR token（正式上線前）

```bash
cd backend
python -m app.import_seats --export seats.csv   # 匯出目前座位配置，可用 Excel 編輯
python -m app.import_seats seats.csv --dry-run # 預覽變更
python -m app.import_seats seats.csv           # 匯入（任何一列錯誤就整批不寫入）
python -m app.seed --regen-qr                  # 以 secrets 重新產生所有 QR token（舊 QR Code 失效）
```

CSV 格式與規則見 [docs/member-a/README.md](docs/member-a/README.md)，範例檔：[backend/samples/seats_law_example.csv](backend/samples/seats_law_example.csv)。

### 登入：政大信箱驗證碼

登入頁輸入學號（或完整的 `學號@g.nccu.edu.tw`）→ 系統寄出 6 位數驗證碼 → 輸入驗證碼即可登入，不需要密碼。第一次登入的信箱會請你填姓名並自動建立學生帳號；信箱帳號等於既有學號時，會綁定到該帳號。

- 只接受 `@g.nccu.edu.tw`；驗證碼只存雜湊、10 分鐘內有效、只能用一次、錯 5 次作廢。
- 重新寄送需間隔 60 秒；同一信箱每小時最多 5 次、同一 IP 每小時最多 20 次。
- **沒有設定 SMTP 時（本機開發）**：不會真的寄信，驗證碼直接顯示在登入畫面（僅限 `DEMO_MODE=1`），並寫入伺服器 log。
- **正式寄信**：設定下方 `SMTP_*` 環境變數。以政大 Google 帳號寄信為例：在該帳號開啟兩步驟驗證並建立「應用程式密碼」，然後

```bash
SMTP_HOST=smtp.gmail.com SMTP_PORT=587 SMTP_USER=寄件帳號@g.nccu.edu.tw SMTP_PASSWORD=應用程式密碼 APP_SECRET=一組固定的隨機字串 python -m uvicorn app.main:app --port 8000
```

### 測試帳號（示範模式）

登入頁有「測試帳號快速登入」按鈕。學號＋密碼登入（密碼 `nccu1234`，資料庫只儲存 PBKDF2 雜湊）只在示範模式開放，供展示與自動化測試使用；`DEMO_MODE=0` 時停用。

| 帳號 | 學號 | 角色 |
|---|---|---|
| 測試學生 A | `113000001` | 學生 |
| 測試學生 B | `113000002` | 學生 |
| 測試學生 C | `113000003` | 學生 |
| 測試學生 D | `113000004` | 學生 |

> 沒有可登入的館員測試帳號；處理檢舉請使用下方的圖書館管理員端（`/staff/`）。館員後台（`#/admin`）的程式仍保留，但示範模式無法登入。

> 同一個瀏覽器同時只能登入一個帳號。要同時操作多個帳號，請使用不同瀏覽器或無痕視窗。

### 圖書館管理員端（超時離席檢舉處理）

獨立頁面 **`/staff/`**（例如 http://127.0.0.1:8000/staff/），登入頁下方也有連結。只提供「檢舉案件列表 → 案件詳細 → 開始處理 → 已檢查並收走物品，釋出座位」，沒有駁回／不予釋出。

- **共用帳號**：所有管理員使用同一組帳密，不需註冊。帳密只從環境變數讀取，在 `backend/.env` 加上：
  ```
  STAFF_USERNAME=library-staff
  STAFF_PASSWORD=請自行設定一組強密碼
  ```
  兩者任一未設定時，管理員端無法登入（回傳 `503 STAFF_LOGIN_NOT_CONFIGURED`）。同一 IP 連續輸入錯誤 5 次會鎖定 10 分鐘。
- **與學生端分開**：管理員端使用獨立的 cookie 與 `scope = staff` 權杖，只能呼叫 `/api/staff/*`；學生或館員後台的權杖也不能呼叫管理員端 API。可以在同一個瀏覽器同時登入學生端與管理員端。
- **案件狀態**：待處理（同學已檢舉）→ 處理中（按下「開始處理」，記錄開始時間）→ 處理中有兩種結果：「已檢查並收走物品，釋出座位」→ 已釋出（記錄釋出時間，被檢舉者記違規一次）；「被檢舉者已回座，撤銷檢舉」→ 已處理・檢舉不成立（座位保留給被檢舉者、維持使用中，不記違規）。兩種結果在管理端與檢舉人的「檢舉紀錄」都顯示為已處理。管理員處理前使用者已回座或離座的案件顯示為「已結束」，不需處理也無法釋出。所有案件紀錄保留、不刪除。
- **釋出座位**：二次確認後，在同一個資料庫交易內把檢舉改為已釋出、結束原使用者的座位紀錄（座位變回空位，原使用者之後的回座／離座會被拒絕）、記違規一次並通知雙方；學生端即時更新。與館員後台「確認檢舉」使用同一套邏輯。

---

## 執行測試

```bash
cd backend
python -m pytest -v
```

目前結果：**231 項全部通過**，涵蓋座位驗收測試 T1～T10、討論室揪團 T1～T12、圖書館管理員端（`tests/test_staff.py`）、邊界值與安全性（`tests/test_extra_*.py`）、座位圖共用快取（`tests/test_seat_cache.py`）與其他規則。另有壓力測試 `tools/load_test.py` 與瀏覽器 XSS 檢查 `tools/xss_check.py`。詳見 [docs/TESTING.md](docs/TESTING.md)。

### 手機測試

電腦與手機連同一個 Wi-Fi，以 `python -m uvicorn app.main:app --host 0.0.0.0 --port 8000` 啟動，手機開啟 `http://<電腦 IP>:8000`。

- **掃描入座**（導覽列）：http 環境下瀏覽器不允許即時相機，請用「拍照辨識」；部署到 HTTPS 後即可直接開相機掃描。也可以直接用手機內建相機掃描 QR Code。
- **產生座位 QR Code**：`python tools/make_seat_qr.py`（預設中正圖書館第一個空位；`--library commerce --seats 1 2`、`--all` 整館、`--base-url` 指定網址），輸出 PNG 與列印頁到 `tools/qr_out/`，需要 `pip install "qrcode[pil]"`。掃描並確認入座後會顯示「入座成功」，可直接暫離／返回座位／離座。
- **入座一定要掃描 QR Code**：座位平面圖不能直接入座，點空位後按「掃描 QR Code 入座」會開啟掃描畫面；入座的座位以掃描到的 QR Code 為準（例如選 274 號但掃到 236 號，會入座 236 號並提示）。API `POST /api/sessions` 只接受 `qr_token`，只給 `seat_id` 會回 `400 QR_REQUIRED`。電腦上示範時可用「拍照／選擇照片辨識」上傳 `tools/qr_out/` 的 QR Code 圖片。
- **加到主畫面**：iPhone Safari → 分享 → 加入主畫面；Android Chrome → 選單 → 加到主畫面。

前端自動走查：見 [tools/frontend_check.py](tools/frontend_check.py) 開頭的說明。

---

## 課堂展示流程（約 5 分鐘）

座位狀態只有「暫離中」（暫離 60 分鐘內）與「可檢舉」（暫離超過 60 分鐘）兩種暫離狀態。真實規則要等 60 分鐘，示範資料中已有暫離超時的座位（橘色「可檢舉」），可直接用來展示檢舉；若要展示 A 自己的座位超時，需實際等待 60 分鐘。

1. **一人一席**：學生 A 進入「中正」→ 點 5 號空位 → 掃描 QR Code 入座；再到「達賢」掃描 3 號的 QR Code → 系統詢問是否釋出中正 5 號 → 確認 → 中正 5 號變回空位。
2. **暫離**：A 在「我的座位」按「暫離」，出現 60:00 倒數；重新整理後倒數不會歸零。
3. **未超時不可檢舉**：登出改用 B，點 A 的座位 → 顯示「暫離超過 60 分鐘後才可以檢舉」，沒有檢舉按鈕。
4. **檢舉**：B 點任一橘色「可檢舉」座位 → 按「檢舉超時暫離」→ 管理員端（`/staff/`）出現待處理案件。座位**不會**被立即釋出，其他同學也不能再重複檢舉。
5. **管理員處理**：登入 `/staff/` → 案件詳細 →「開始處理」→「已檢查並收走物品，釋出座位」→ 座位釋出，被檢舉者違規次數 +1，B 收到「你的檢舉已處理」。
6. **檢舉不成立**：另一件案件按「開始處理」→「被檢舉者已回座，撤銷檢舉」→ 座位維持使用中、不記違規。

### 討論室揪團展示（約 3 分鐘）

1. 任一學生 →「討論室揪團」→「尋找討論室」：依圖書館、日期、時段、人數篩選，頁面上方標示**測試資料**。
2. 「揪團大廳」：A 加入「會計學期末小組報告討論」（seed 中已有 2/3 人）→ 立即**自動成團**，所有成員收到通知，群組聊天室開放；場地狀態為「已成團，待確認場地預約」。
3. 在聊天室發訊息 → 用 B 或 C（無痕視窗）也看得到；重新整理後仍在。
4. 「＋ 發起揪團」：填寫表單，討論室可指定或讓系統推薦。
5. 場地預約確認屬於館員後台功能，目前沒有可登入的館員測試帳號，展示時停在「待確認場地預約」。
6. 個人檔案 →「我的揪團」：分類查看發起／參加／招募中／已成團／未成團／過去的活動（seed 中「微積分期中考衝刺」為已結束的活動，含聊天紀錄）。

---

## 專案結構

```
backend/
  app/
    main.py          FastAPI 進入點、背景排程、錯誤處理、提供前端靜態檔
    config.py        規則參數（暫離 60 分鐘）與環境變數
    schema.sql       資料表、唯一索引、觸發器
    db.py            連線與交易（BEGIN IMMEDIATE）
    services.py      核心商業邏輯（入座、換座、暫離、回座、離座、檢舉、館員確認釋出／撤銷）
    seed.py          Seed Script（五館座位、測試帳號、目前狀態、7 天歷史資料、討論室示範資料）、QR token 重新產生
    group_services.py 討論室揪團商業邏輯（發起、加入、自動成團、聊天、場地預約確認、排程）
    room_gateway.py  討論室預約系統介接層（目前為 Mock；未來串接政大系統只需新增實作）
    import_seats.py  座位配置 CSV 匯入／匯出
    clock.py         後端時鐘（測試可模擬時間經過）
    security.py      密碼雜湊、權杖、學號遮蔽
    deps.py          登入驗證與管理員權限
    routers/         auth / libraries / sessions / reports / me / admin / events / dev / groups
  tests/             pytest 驗收測試
frontend/
  index.html
  manifest.json      PWA 設定（可加到手機主畫面）
  floorplans/        實際平面圖：commerce.png、zhongzheng-2f/3f/4f.png、social-b1/1f/2f.png、daxian-2f/3f/4f/5f/7f.png、law-2f.png（原圖）、.json（座位位置與分區）
  icons/             PWA 圖示（make_icons.py 產生）
  vendor/jsQR.js     QR Code 解碼（Apache-2.0，給沒有 BarcodeDetector 的瀏覽器）
  css/style.css
  js/app.js          路由、導覽列、即時更新、深色模式切換
  js/api.js          API 呼叫
  js/actions.js      入座／暫離／回座／離座／檢舉操作
  js/groups-ui.js    揪團卡片、我的揪團、發起揪團表單、加入／退出／取消
  js/views/          login, dashboard, library, qr, scan（相機掃描）, profile, admin, groups, group-detail
tools/
  frontend_check.py  前端自動走查與無障礙檢查（Playwright + Edge）
  extract_floorplan.py  從平面圖自動擷取座位位置（Pillow + SciPy）
docs/
  ARCHITECTURE.md    架構、資料庫設計、核心規則保護方式
  FRONTEND.md        學生端前端：測試案例表、錯誤訊息、Use Case、畫面流程、UI 設計說明
  TEAM.md            三人分工細節、時程、Git 流程
  member-a/          成員 A：座位匯入說明、學習指引、ER 圖／狀態圖／循序圖
  TESTING.md         測試文件
```

---

## API 一覽

所有 API 都需要登入（`/api/auth/*` 除外），未登入回傳 `401 UNAUTHORIZED`；`/api/admin/*` 需要館員權限，否則 `403 FORBIDDEN`。錯誤格式統一為：

```json
{ "error": { "code": "SELF_REPORT", "message": "不能檢舉自己的座位" } }
```

| Method | Path | 說明 |
|---|---|---|
| POST | `/api/auth/email/request-code` | 寄送登入驗證碼 `{email}`（可只填學號） |
| POST | `/api/auth/email/verify` | 驗證碼登入 `{email, code, name?}`（第一次登入需 `name`；設定 HttpOnly cookie） |
| GET | `/api/auth/methods` | 可用的登入方式、信箱網域、是否已設定寄信 |
| POST | `/api/auth/login` | 學號＋密碼登入（**僅示範模式**） |
| POST | `/api/auth/demo-login` | 示範模式：測試帳號一鍵登入 |
| GET | `/api/auth/demo-accounts` | 示範模式：測試帳號清單 |
| POST | `/api/auth/logout` | 登出（刪除權杖） |
| GET | `/api/libraries` | 五館資訊與即時統計（含使用率 `utilization`、人流量 `crowd_rate`） |
| GET | `/api/libraries/:id/seats` | 指定館別座位與狀態（剩餘秒數由後端計算） |
| GET | `/api/seats/qr/:token` | 由 QR Code 取得座位 |
| POST | `/api/sessions` | 入座 `{seat_id}` 或 `{qr_token}`，換座需 `confirm_switch: true` |
| POST | `/api/sessions/:id/away` | 暫離 |
| POST | `/api/sessions/:id/return` | 返回座位 |
| POST | `/api/sessions/:id/leave` | 主動離座 |
| POST | `/api/reports` | 提出檢舉 `{session_id}`（暫離超過 60 分鐘才可檢舉；1 人檢舉即通知館員） |
| GET | `/api/me` | 個人資料與目前座位 |
| GET | `/api/me/history` | 操作紀錄（新到舊） |
| GET | `/api/me/reports` | 我的檢舉紀錄 |
| GET | `/api/me/violations` | 違規紀錄 |
| GET | `/api/me/notifications` | 站內通知；`POST .../:id/read`、`POST .../read-all` 標為已讀 |
| GET | `/api/events` | SSE 即時更新串流 |
| GET | `/api/admin/seats` | 所有座位（含使用者） |
| POST | `/api/admin/seats/:id/release` | 手動釋出 `{reason, record_violation}` |
| GET | `/api/admin/reports` | 所有檢舉（可依狀態、館別篩選） |
| GET | `/api/admin/reports/:id` | 檢舉詳細（同座位紀錄的所有檢舉與處理歷程） |
| POST | `/api/admin/reports/:id/review` | 覆核 `{action: "confirm" \| "revoke", note}`；confirm = 已收走物品，釋出座位並記違規 |
| GET | `/api/admin/statistics` | 統計報表 |
| GET | `/api/admin/logs` | 館員操作紀錄 |
| POST | `/api/dev/sessions/:id/fast-forward` | 示範工具：時間快轉（館員＋示範模式） |
| POST | `/api/dev/reseed` | 示範工具：重建示範資料 |
| GET | `/api/discussion/meta` | 有討論室的圖書館、開放時間、可預約日期範圍、資料來源（`is_live=false` = 測試資料） |
| GET | `/api/discussion/rooms` | 討論室與可預約時段；篩選 `library_id`、`date`、`start`+`end`、`min_capacity` |
| GET | `/api/discussion/recommend` | 依館別、時段、人數推薦空閒討論室 |
| GET | `/api/groups` | 揪團大廳（只列出招募中的揪團）；`library_id`、`date`、`q` |
| POST | `/api/groups` | 發起揪團（`room_id` 省略 = 系統推薦） |
| GET | `/api/groups/mine` | 我發起與參加的揪團 |
| GET | `/api/groups/:id` | 揪團詳情（成員名單只給成員與館員） |
| POST | `/api/groups/:id/join` · `/leave` · `/cancel` | 加入／退出（成團前）／取消（發起人） |
| GET/POST | `/api/groups/:id/messages` | 群組聊天室（僅成員；`after_id` 增量讀取） |
| POST | `/api/staff/login` · `/logout` | 管理員端：共用帳密登入 `{username, password}`／登出 |
| GET | `/api/staff/reports` | 管理員端：檢舉案件列表（新到舊）；`status=pending\|processing\|released\|ended`、`library_id` |
| GET | `/api/staff/reports/:id` | 管理員端：案件詳細（座位、原使用狀態、處理時間、座位紀錄） |
| POST | `/api/staff/reports/:id/start` | 管理員端：開始處理（待處理 → 處理中） |
| POST | `/api/staff/reports/:id/release` | 管理員端：`{confirm: true}` 釋出座位（→ 已釋出；不可重複） |
| POST | `/api/staff/reports/:id/revoke` | 管理員端：`{confirm: true}` 被檢舉者已回座，撤銷檢舉（座位改回使用中，不記違規） |
| GET | `/api/discussion/bookings` | 館員：成團後的場地預約申請 |
| POST | `/api/discussion/bookings/:id/review` | 館員：`{action: "confirm" \| "reject", external_ref, note}` |

揪團錯誤代碼：`409 ALREADY_JOINED`、`409 GROUP_FULL`、`409 RECRUITMENT_CLOSED`、`409 GROUP_FAILED`、`409 GROUP_CANCELLED`、`409 ROOM_TIME_CONFLICT`、`409 NO_ROOM_AVAILABLE`、`409 SCHEDULE_CONFLICT`、`409 GROUP_NOT_FORMED`、`409 CHAT_READ_ONLY`、`403 NOT_MEMBER`、`403 NOT_ORGANIZER`。

錯誤代碼：`401 UNAUTHORIZED`、`403 SELF_REPORT`、`403 NOT_OWNER`、`403 STUDENT_ONLY`、`403 FORBIDDEN`、`404 SESSION_NOT_FOUND`、`404 SEAT_NOT_FOUND`、`409 DUPLICATE_REPORT`、`409 SEAT_TAKEN`、`409 SWITCH_REQUIRED`、`409 ALREADY_REPORTED`、`409 SEAT_RELEASED`、`409 REPORT_NOT_PENDING`、`409 ALREADY_CONFIRMED`、`409 INVALID_STATE`、`422 NOT_OVERDUE`、`422 NOT_AWAY`、`422 VALIDATION_ERROR`。

---

## 環境變數

| 變數 | 預設 | 說明 |
|---|---|---|
| `SEAT_DB_PATH` | `backend/data/seats.db` | SQLite 檔案位置 |
| `DEMO_MODE` | `1`（Docker 映像檔為 `0`） | 示範模式：測試帳號一鍵登入、QR 測試連結、快轉工具。**正式上線請設為 `0`**；開啟時啟動 log 會顯示警告 |
| `AUTO_SEED` | `1` | 資料庫為空時自動建立示範資料 |
| `ENABLE_SCHEDULER` | `1` | 背景排程（暫離超時標記為可檢舉） |
| `SWEEP_INTERVAL_SECONDS` | `5` | 排程檢查間隔 |
| `COOKIE_SECURE` | `0` | 部署在 HTTPS 時設為 `1` |
| `SMTP_HOST` | （空） | 寄信伺服器；空白 = 開發模式，不實際寄信 |
| `SMTP_PORT` | `587` | |
| `SMTP_USER` / `SMTP_PASSWORD` | （空） | SMTP 帳號與（應用程式）密碼 |
| `SMTP_FROM` | 同 `SMTP_USER` | 寄件人 |
| `SMTP_SSL` | `0` | `1` = SMTPS（port 465）；`0` = STARTTLS |
| `APP_SECRET` | 啟動時隨機 | 驗證碼雜湊密鑰，**正式環境請設定固定值** |
| `STAFF_USERNAME` / `STAFF_PASSWORD` | （空） | 圖書館管理員端共用帳密；未設定時管理員端無法登入 |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1,::1` | （uvicorn 讀取）信任哪些反向代理的 `X-Forwarded-For`；限流依此取得使用者 IP。見「部署」 |

---

## 部署

### 單機（例如學校 VM）

```bash
cd backend
pip install -r requirements.txt
DEMO_MODE=0 COOKIE_SECURE=1 python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --proxy-headers
```

後端只聽 `127.0.0.1`，由前面的 Nginx 對外並設定 HTTPS。uvicorn 預設只信任來自 `127.0.0.1` 的代理標頭，
所以 Nginx **一定要把使用者 IP 傳進來**，否則所有人都會被當成 `127.0.0.1`，全校共用「每小時 20 次寄驗證碼」
與「館員端錯 5 次鎖定」的額度。SSE 路徑需關閉緩衝：

```nginx
# 以使用者的真實 IP 覆寫（不要用 $proxy_add_x_forwarded_for 附加，避免使用者自行偽造的標頭被沿用）
proxy_set_header X-Forwarded-For   $remote_addr;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_set_header Host              $host;

# 座位圖 JSON 約 400 KB（中正），壓縮後約十分之一
gzip on;
gzip_types application/json;

location /api/events {
    proxy_pass http://127.0.0.1:8000;
    proxy_buffering off;
    proxy_read_timeout 1h;
}
location / { proxy_pass http://127.0.0.1:8000; }
```

### Docker

映像檔預設 `DEMO_MODE=0`（正式模式）。

```bash
docker build -t nccu-seats .

# 正式：只對本機開放，由主機上的 Nginx（設定同上，proxy_pass 指向 127.0.0.1:8000）對外。
# 容器看到的來源是 Docker 閘道 IP，因此信任代理標頭（埠只綁 127.0.0.1，外部無法直接連進容器偽造標頭）。
docker run -p 127.0.0.1:8000:8000 -e FORWARDED_ALLOW_IPS="*" -e COOKIE_SECURE=1 \
  -e APP_SECRET=... -e SMTP_HOST=... -e SMTP_USER=... -e SMTP_PASSWORD=... \
  -v nccu-seats-data:/app/backend/data nccu-seats

# 課堂展示：明確開啟示範模式
docker run -p 8000:8000 -e DEMO_MODE=1 -v nccu-seats-demo:/app/backend/data nccu-seats
```

⚠️ 不要在對外開放的埠（例如 `-p 8000:8000`）上設定 `FORWARDED_ALLOW_IPS="*"`：任何人都能偽造 `X-Forwarded-For` 繞過限流。

（Dockerfile 已提供，但開發環境的 Docker daemon 未啟動，**尚未實際建置測試**。）

### 注意事項

- SQLite 版本請使用**單一 worker**。即時更新的版本號存在資料庫，多程序也能運作，但寫入併發量大時建議改用 PostgreSQL（schema 中的部分唯一索引與觸發器在 PostgreSQL 都有對應語法，需改寫 `db.py` 與觸發器）。
- 正式上線前必須：`DEMO_MODE=0`、設定 `SMTP_*` 與 `APP_SECRET`、執行 `python -m app.seed --regen-qr` 重新產生所有座位的 QR token（seed 使用固定亂數種子方便測試，token 可被預測）。

---

## 尚未完成／限制（誠實標示）

| 項目 | 狀態 |
|---|---|
| 政大 SSO 串接 | **未實作**。已預留 `users.auth_provider` 欄位與 `/api/auth/sso/nccu` 端點（目前回傳 501）。 |
| 正式寄信 | 已實作 SMTP 寄送，但需要提供寄件帳號（例如政大 Google 帳號＋應用程式密碼）才會真的寄出；未設定時僅限示範模式在畫面顯示驗證碼。 |
| 各館實際平面圖 | 五館皆已依平面圖建立（`frontend/floorplans/`）。座位位置以 `tools/extract_floorplan.py` 擷取，見 [docs/FRONTEND.md](docs/FRONTEND.md)；座位配置也可用 `python -m app.import_seats` 以 CSV 匯入。 |
| 簡訊／Email 通知 | 未實作，原型階段只有站內通知與即時更新。 |
| QR Code 圖片產生 | 館員後台可顯示 QR Code，使用 cdnjs 的 `qrcode-generator`，**需要網路**；離線時改顯示連結。 |
| PostgreSQL | 未實作，目前使用 SQLite。 |
| 政大討論室預約系統串接 | **未實作**。討論室名稱與各室人數範圍（最低報到人數～上限）依「國立政治大學圖書館討論空間借用要點」（111.10.21 修訂），最低成團人數不得少於所選討論室的最低報到人數；可預約時段與既有預約仍為 seed 測試資料（頁面明確標示）。成團後場地為「待確認」，由館員人工確認；`room_gateway.py` 已預留介接層，串接後可在成團時自動確認並避免重複預約。 |
| 法學院圖書館討論室 | 借用要點未列出法學院圖書館的討論空間，seed 未建立討論室；需要時在 `seed.DISCUSSION_ROOMS` 加入即可。 |
| 前端自動化測試 | 沒有正式的前端測試框架（環境無 Node.js）。前端以無頭瀏覽器手動走過主要流程，見 TESTING.md。 |
