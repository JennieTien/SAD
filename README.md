# 政大圖書館座位共享與反佔位系統

國立政治大學五間圖書館（中正、達賢、商院、法學院、綜院）的座位即時查詢、入座登記、暫離計時、雙人檢舉與自動釋出系統。

- 後端：Python 3.11 + FastAPI，SQLite 關聯式資料庫（以交易與資料庫限制保護核心規則）
- 前端：原生 HTML / CSS / JavaScript（ES Modules，**不需要 Node.js、不需要 build**），由後端同一個服務提供
- 即時更新：Server-Sent Events，另有每 20 秒定時同步作為備援
- 排程：後端背景工作每 5 秒檢查一次逾時座位，不依賴使用者開啟網頁

> **商院圖書館**的座位圖是依實際平面配置圖重繪的簡易示意圖（布局與原圖相同，233 個座位，可點選）；其他四館的座位數量與排列仍為企畫書示範資料，**不代表實際座位數與平面配置**。
>
> ⚠️ 從舊版更新後請執行一次 `python -m app.seed --reset`：商院座位從 30 個改為依平面圖的 233 個，舊資料庫的座位對不上平面圖時，座位頁會自動改用方格圖並提示重建。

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

也可以用館員帳號在「館員後台 → 重建示範資料」按鈕執行（僅示範模式）。

### 測試帳號

登入頁有「測試帳號快速登入」按鈕，也可以輸入學號與密碼登入。密碼皆為 `nccu1234`（資料庫只儲存 PBKDF2 雜湊）。

| 帳號 | 學號 | 角色 |
|---|---|---|
| 測試學生 A | `113000001` | 學生 |
| 測試學生 B | `113000002` | 學生 |
| 測試學生 C | `113000003` | 學生 |
| 圖書館館員 | `admin001` | 管理員 |

> 同一個瀏覽器同時只能登入一個帳號。要同時操作多個帳號，請使用不同瀏覽器或無痕視窗。

---

## 執行測試

```bash
cd backend
python -m pytest -v
```

目前結果：**49 項全部通過**，涵蓋驗收測試 T1～T10 與其他規則。詳見 [docs/TESTING.md](docs/TESTING.md)。

### 手機測試

電腦與手機連同一個 Wi-Fi，以 `python -m uvicorn app.main:app --host 0.0.0.0 --port 8000` 啟動，手機開啟 `http://<電腦 IP>:8000`。

- **掃描入座**（導覽列）：http 環境下瀏覽器不允許即時相機，請用「拍照辨識」；部署到 HTTPS 後即可直接開相機掃描。也可以直接用手機內建相機掃描 QR Code。
- **加到主畫面**：iPhone Safari → 分享 → 加入主畫面；Android Chrome → 選單 → 加到主畫面。

前端自動走查：見 [tools/frontend_check.py](tools/frontend_check.py) 開頭的說明。

---

## 課堂展示流程（約 5 分鐘）

真實規則要等 30 分鐘／15 分鐘，示範模式提供館員專用的「快轉」按鈕，只會把該筆座位紀錄的時間往前推，不改變任何判斷邏輯。

1. **一人一席**：學生 A 進入「中正」→ 點 5 號空位 → 確認入座；再到「達賢」點 3 號 → 系統詢問是否釋出中正 5 號 → 確認 → 中正 5 號變回空位。
2. **暫離**：A 在「我的座位」按「暫離」，出現 30:00 倒數；重新整理後倒數不會歸零。
3. **未超時不可檢舉**：登出改用 B，點 A 的座位 → 顯示「暫離超過 30 分鐘後才可以檢舉」，沒有檢舉按鈕。
4. **快轉**：用館員登入 → 館員後台 → 座位管理 → 達賢 → A 的座位按「快轉 31 分」。
5. **雙人檢舉**：B 檢舉（1/2 人）→ C 檢舉（2/2）→ 座位變為橘色「待回座」。A 登入後首頁出現紅色提醒與 15 分鐘倒數，通知鈴鐺有未讀通知。
6. **期限內回座**：A 按「返回座位」→ 恢復使用中，違規次數仍為 0。
   **或逾時**：館員按「快轉 16 分」→ 系統自動釋出，A 的違規次數 +1。
7. **誤檢舉撤銷**：館員後台 → 檢舉管理 → 詳細 → 「撤銷誤檢舉」，座位由待回座恢復為暫離中，不記違規。
8. **統計報表**：館員後台 → 統計報表。

---

## 專案結構

```
backend/
  app/
    main.py          FastAPI 進入點、背景排程、錯誤處理、提供前端靜態檔
    config.py        規則參數（30 分鐘、15 分鐘、2 人門檻）與環境變數
    schema.sql       資料表、唯一索引、觸發器
    db.py            連線與交易（BEGIN IMMEDIATE）
    services.py      核心商業邏輯（入座、換座、暫離、回座、離座、檢舉、自動釋出、館員操作）
    seed.py          Seed Script（五館座位、測試帳號、目前狀態、7 天歷史資料）
    clock.py         後端時鐘（測試可模擬時間經過）
    security.py      密碼雜湊、權杖、學號遮蔽
    deps.py          登入驗證與管理員權限
    routers/         auth / libraries / sessions / reports / me / admin / events / dev
  tests/             pytest 驗收測試
frontend/
  index.html
  manifest.json      PWA 設定（可加到手機主畫面）
  floorplans/        實際平面圖：commerce.png、zhongzheng-b1/2f/3f/4f.png、social-b1/1f/2f.png、daxian-2f/3f/4f/5f/7f.png、law-2f.png（原圖）、.json（座位位置與分區）
  icons/             PWA 圖示（make_icons.py 產生）
  vendor/jsQR.js     QR Code 解碼（Apache-2.0，給沒有 BarcodeDetector 的瀏覽器）
  css/style.css
  js/app.js          路由、導覽列、即時更新、深色模式切換
  js/api.js          API 呼叫
  js/actions.js      入座／暫離／回座／離座／檢舉操作
  js/views/          login, dashboard, library, qr, scan（相機掃描）, profile, admin
tools/
  frontend_check.py  前端自動走查與無障礙檢查（Playwright + Edge）
  extract_floorplan.py  從平面圖自動擷取座位位置（Pillow + SciPy）
docs/
  ARCHITECTURE.md    架構、資料庫設計、核心規則保護方式
  FRONTEND.md        學生端前端：測試案例表、錯誤訊息、Use Case、畫面流程、UI 設計說明
  TEAM.md            三人分工細節、時程、Git 流程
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
| POST | `/api/auth/login` | 學號＋密碼登入（設定 HttpOnly cookie） |
| POST | `/api/auth/demo-login` | 示範模式：測試帳號一鍵登入 |
| GET | `/api/auth/demo-accounts` | 示範模式：測試帳號清單 |
| POST | `/api/auth/logout` | 登出（刪除權杖） |
| GET | `/api/auth/sso/nccu` | 政大 SSO（**尚未實作**，回傳 501） |
| GET | `/api/libraries` | 五館資訊與即時統計 |
| GET | `/api/libraries/:id/seats` | 指定館別座位與狀態（剩餘秒數由後端計算） |
| GET | `/api/seats/qr/:token` | 由 QR Code 取得座位 |
| POST | `/api/sessions` | 入座 `{seat_id}` 或 `{qr_token}`，換座需 `confirm_switch: true` |
| POST | `/api/sessions/:id/away` | 暫離 |
| POST | `/api/sessions/:id/return` | 返回座位 |
| POST | `/api/sessions/:id/leave` | 主動離座 |
| POST | `/api/reports` | 提出檢舉 `{session_id}` |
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
| POST | `/api/admin/reports/:id/review` | 覆核 `{action: "confirm" \| "revoke", note}` |
| GET | `/api/admin/statistics` | 統計報表 |
| GET | `/api/admin/logs` | 館員操作紀錄 |
| POST | `/api/dev/sessions/:id/fast-forward` | 示範工具：時間快轉（館員＋示範模式） |
| POST | `/api/dev/reseed` | 示範工具：重建示範資料 |

錯誤代碼：`401 UNAUTHORIZED`、`403 SELF_REPORT`、`403 NOT_OWNER`、`403 STUDENT_ONLY`、`403 FORBIDDEN`、`404 SESSION_NOT_FOUND`、`404 SEAT_NOT_FOUND`、`409 DUPLICATE_REPORT`、`409 SEAT_TAKEN`、`409 SWITCH_REQUIRED`、`409 ALREADY_FLAGGED`、`409 DEADLINE_PASSED`、`409 INVALID_STATE`、`422 NOT_OVERDUE`、`422 NOT_AWAY`、`422 VALIDATION_ERROR`。

---

## 環境變數

| 變數 | 預設 | 說明 |
|---|---|---|
| `SEAT_DB_PATH` | `backend/data/seats.db` | SQLite 檔案位置 |
| `DEMO_MODE` | `1` | 示範模式：測試帳號一鍵登入、QR 測試連結、快轉工具。**正式上線請設為 `0`** |
| `AUTO_SEED` | `1` | 資料庫為空時自動建立示範資料 |
| `ENABLE_SCHEDULER` | `1` | 背景排程（逾時自動釋出） |
| `SWEEP_INTERVAL_SECONDS` | `5` | 排程檢查間隔 |
| `COOKIE_SECURE` | `0` | 部署在 HTTPS 時設為 `1` |

---

## 部署

### 單機（例如學校 VM）

```bash
cd backend
pip install -r requirements.txt
DEMO_MODE=0 COOKIE_SECURE=1 python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

前面放 Nginx 反向代理並設定 HTTPS。SSE 路徑需關閉緩衝：

```nginx
location /api/events {
    proxy_pass http://127.0.0.1:8000;
    proxy_buffering off;
    proxy_read_timeout 1h;
}
location / { proxy_pass http://127.0.0.1:8000; }
```

### Docker

```bash
docker build -t nccu-seats .
docker run -p 8000:8000 -v nccu-seats-data:/app/backend/data nccu-seats
```

（Dockerfile 已提供，但開發環境的 Docker daemon 未啟動，**尚未實際建置測試**。）

### 注意事項

- SQLite 版本請使用**單一 worker**。即時更新的版本號存在資料庫，多程序也能運作，但寫入併發量大時建議改用 PostgreSQL（schema 中的部分唯一索引與觸發器在 PostgreSQL 都有對應語法，需改寫 `db.py` 與觸發器）。
- 正式上線前必須：`DEMO_MODE=0`、串接政大 SSO、重新產生所有座位的 QR token（seed 使用固定亂數種子方便測試，正式環境應改用 `secrets` 產生）。

---

## 尚未完成／限制（誠實標示）

| 項目 | 狀態 |
|---|---|
| 政大 SSO 串接 | **未實作**。已預留 `users.auth_provider` 欄位與 `/api/auth/sso/nccu` 端點（目前回傳 501）。 |
| 各館實際平面圖 | 商院已依平面圖建立（`frontend/floorplans/commerce.*`）。其他四館取得平面圖後，用 `tools/extract_floorplan.py` 擷取座位並加入 `seed.FLOORPLAN_LIBRARIES`，見 [docs/FRONTEND.md](docs/FRONTEND.md#35-平面圖座位圖商院)。 |
| 簡訊／Email 通知 | 未實作，原型階段只有站內通知與即時更新。 |
| QR Code 圖片產生 | 館員後台可顯示 QR Code，使用 cdnjs 的 `qrcode-generator`，**需要網路**；離線時改顯示連結。 |
| PostgreSQL | 未實作，目前使用 SQLite。 |
| 前端自動化測試 | 沒有正式的前端測試框架（環境無 Node.js）。前端以無頭瀏覽器手動走過主要流程，見 TESTING.md。 |
