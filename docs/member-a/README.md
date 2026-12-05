# 成員 A：資料庫與核心座位邏輯

對應 [TEAM.md](../TEAM.md) 成員 A 的 🔴 必做項目。

## 完成狀態

| 項目 | 狀態 | 位置 |
|---|---|---|
| 座位配置匯入工具（CSV） | ✅ 完成 | [backend/app/import_seats.py](../../backend/app/import_seats.py)、範例 [backend/samples/seats_law_example.csv](../../backend/samples/seats_law_example.csv) |
| 正式環境 QR token 重新產生 | ✅ 完成 | `regenerate_qr_tokens()` in [backend/app/seed.py](../../backend/app/seed.py) |
| 新功能的測試 | ✅ 完成（21 項） | [backend/tests/test_member_a.py](../../backend/tests/test_member_a.py) |
| ER Diagram | ✅ 完成 | [diagrams.md](diagrams.md#1-er-diagram) |
| 座位狀態圖 | ✅ 完成 | [diagrams.md](diagrams.md#2-座位狀態圖state-diagram) |
| 換座循序圖 | ✅ 完成 | [diagrams.md](diagrams.md#3-換座循序圖sequence-diagram) |
| 理解與接手（讀懂程式、能回答問題） | 📖 需本人完成 | 下方「學習指引」整理了重點與答案，請對照程式碼閱讀並自己跑一次測試 |
| 課堂展示第 1、2 步 | 🎤 需本人練習 | 見 README「課堂展示流程」 |

---

## 一、座位 CSV 匯入工具

取得各館實際平面圖後，用來取代 seed 的示範排列。在 `backend/` 目錄執行：

```bash
# 1. 匯出目前的座位配置（可用 Excel 開啟編輯）
python -m app.import_seats --export seats.csv

# 2. 編輯後先預覽，不會寫入
python -m app.import_seats seats.csv --dry-run

# 3. 正式匯入
python -m app.import_seats seats.csv

# 只保留 CSV 列出的座位（該館未列出的座位停用；有人使用中則整批失敗）
python -m app.import_seats seats.csv --deactivate-missing
```

### CSV 格式

```csv
library,seat_no,zone,pos_row,pos_col
law,1,示範 A 區,1,1
law,2,示範 A 區,1,2
```

| 欄位 | 說明 |
|---|---|
| `library` | 館別代碼 `zhongzheng`／`daxian`／`commerce`／`law`／`social`，或完整館名（例如「法學院圖書館」） |
| `seat_no` | 座位編號，同館不可重複 |
| `zone` | 區域名稱，可空白；座位圖依區域分組顯示 |
| `pos_row`、`pos_col` | 座位圖中的列、欄（正整數）；同館同一格不可重複。座位圖每兩欄之間會自動留走道 |

Excel 存檔時請選「CSV UTF-8（逗號分隔）」，中文才不會亂碼。

### 行為與保證

- **全有或全無**：先驗證全部資料，任何一列錯誤（館別不存在、編號重複、位置重複、非正整數、缺欄位）就不寫入任何資料，並列出所有錯誤與 CSV 行號。寫入階段若發生位置衝突，整批交易回滾，包含其他館別已處理的部分。
- **既有座位保留 QR token**：以「館別＋座位編號」比對，只更新區域與位置，已列印的 QR Code 不必重印。
- **新座位自動產生不可預測的 QR token**（`secrets.token_urlsafe`）。
- **位置互換可以正常處理**（例如 1 號和 2 號交換位置）。實作上先把要移動的座位搬到暫時位置，避免撞到唯一限制。
- **不影響使用中的座位**：正在使用的座位只會改變位置，使用狀態不變；但不能被停用。
- **停用不刪除**：停用的座位 `is_active = 0`，不出現在座位圖、不能入座、QR Code 失效；歷史紀錄保留。重新列入 CSV 即可恢復啟用。
- 匯入後自動更新 `library.total_seats` 與 `layout_cols`，並通知已開啟網頁的使用者重新整理。

> 範例 CSV 只用來示範檔案格式：區域名稱「示範 A 區／示範 B 區」與座位排列都是虛構的，**不代表法學院圖書館的實際分區或配置**。取得實際平面圖後，請依現場的分區名稱與位置重新填寫。

---

## 二、QR token 重新產生

seed 為了讓每次測試結果一致，QR token 是用固定亂數種子產生的，**可以被預測**。正式上線前必須執行：

```bash
python -m app.seed --regen-qr
```

- 使用 `secrets.token_urlsafe(16)`（約 22 字元、128 位元隨機），所有 token 互不相同。
- 舊的 QR Code 全部失效（掃描回傳 404），需要從館員後台重新列印。
- 不影響目前的座位使用狀態。整批在同一個交易內完成。

---

## 三、學習指引（理解與接手）

以下是 TEAM.md 要求成員 A 能回答的問題與參考答案。**請打開對應程式碼逐行對照**，並親自執行 `python -m pytest -v tests/test_acceptance.py -k "T1 or T6 or T7 or T8"`。

### Q1. 為什麼一人一席要用「部分唯一索引」，而不是一般的 UNIQUE？

```sql
CREATE UNIQUE INDEX ux_session_active_user ON seat_session(user_id) WHERE status <> 'ended';
```

`seat_session` 保存**所有歷史紀錄**，同一位學生一學期會有幾百筆。一般的 `UNIQUE(user_id)` 會讓他一輩子只能入座一次。部分唯一索引只對「尚未結束」的紀錄生效：歷史紀錄不受限，但同一時間最多只能有一筆有效紀錄。同理，`ux_session_active_seat` 保證同一座位同時只有一人。

### Q2. `trg_session_no_reopen` 防止什麼？

防止把 `ended` 的 session 改回 `occupied`／`away`。如果允許「復活」，可能出現：座位已經被別人使用，舊 session 又變回有效，同一座位兩筆有效紀錄（雖然部分唯一索引也會擋）；或是被館員確認檢舉釋出、已記違規的紀錄被改回使用中，規避處罰。結束就是結束，要再使用必須新建一筆入座紀錄。

### Q3. `CHECK ((status = 'ended') = (ended_at IS NOT NULL))` 保證什麼？

狀態與結束時間必須一致：結束的 session 一定有結束時間，未結束的一定沒有。這對應規則「釋出座位後必須將 session 結束」，避免出現「狀態寫 ended 但沒有結束時間」或「有結束時間卻還是使用中」的矛盾資料，統計報表也因此可信。

### Q4. `BEGIN IMMEDIATE` 和一般 `BEGIN` 有什麼差別？為什麼能防止同時搶位？

SQLite 的一般 `BEGIN` 是延遲交易，等到第一次寫入才取得寫入鎖。兩個請求可能同時讀到「座位是空的」，都通過檢查，再先後寫入，形成競爭條件（race condition）。

`BEGIN IMMEDIATE` 在交易**一開始**就取得寫入鎖，第二個請求必須等第一個交易結束才能開始讀。等它讀到資料時，座位已經是「使用中」，因此會得到 `409 SEAT_TAKEN`。萬一仍有漏洞，部分唯一索引會讓第二筆 INSERT 失敗，程式攔截 `IntegrityError` 一樣回傳 409。測試 T8 用兩條執行緒同時搶位，重複 5 次驗證。

程式位置：`db.transaction()`、`services.sit()` 中的 `except sqlite3.IntegrityError`。

### Q5. 換座時新座位被搶走，為什麼原座位不會被釋出？

「結束原 session」和「建立新 session」在同一個 `transaction()` 中。建立新 session 失敗會拋出例外，`transaction()` 執行 `ROLLBACK`，前面結束原座位的動作也一起撤銷，使用者仍保有原座位。測試：`test_T1b_switch_rolls_back_when_target_taken`。

### Q6. 為什麼每個寫入動作開頭都先呼叫 `sweep()`？

背景排程每 5 秒才執行一次。sweep 負責把「暫離已滿 60 分鐘」的座位標記為已通知（寫入 `away_overdue` 紀錄並通知使用者）。動作前先 sweep，可以確保紀錄與通知的順序正確，不會因為排程還沒跑就漏掉「超時」這一步。注意：座位**不會**被 sweep 自動釋出，釋出一律由館員確認檢舉後執行（測試：`test_no_automatic_release_without_admin`）。

讀取 API 則呼叫 `run_sweep()`：先用便宜的查詢判斷有沒有需要處理的資料，真的需要才開寫入交易，避免每次讀取都搶寫入鎖。

### Q7. 沒有人開網頁時，暫離超時的使用者如何收到通知？

`main.py` 的 `lifespan` 啟動時建立背景工作 `scheduler_loop()`，每 `SWEEP_INTERVAL_SECONDS`（預設 5 秒）呼叫 `sweep_once()`。它不依賴任何 HTTP 請求。測試 `test_overdue_seat_becomes_reportable_and_owner_notified` 直接呼叫 `sweep_once()`，不經過 API，證明這一點。

### Q8. 為什麼重新整理後暫離倒數不會歸零？

開始暫離的時間 `away_since` 存在資料庫。每次 API 回應都由後端用 `now - away_since` 計算 `away_elapsed_seconds` 與 `away_remaining_seconds`（`services.describe_session()`）。前端只負責在兩次同步之間每秒遞減顯示，不保存任何計時狀態。

### Q9. 測試如何模擬「暫離 61 分鐘」而不用真的等？

所有時間都來自 `clock.now()`。測試呼叫 `clock.advance(minutes=61)` 讓後端時鐘往前跳，商業邏輯完全不用改。展示時的「快轉」按鈕則是把該筆 session 的時間戳記往前推，兩者都不改變判斷規則。

### 建議練習

1. 在 `schema.sql` 暫時拿掉 `ux_session_active_seat`，執行 `pytest -k T8b`，觀察測試失敗，再改回來。
2. 把 `db.transaction()` 的 `BEGIN IMMEDIATE` 改成 `BEGIN`，執行 `pytest -k T8` 數次，思考為什麼結果仍可能通過（提示：唯一索引是最後防線）。
3. 用 `python -m app.import_seats --export` 匯出座位，在 Excel 中把某館改成另一種排列再匯入，打開網頁確認座位圖變化。
