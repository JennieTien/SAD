# 測試文件

## 執行方式

```bash
cd backend
python -m pytest -v
```

- 每個測試使用一份獨立的資料庫副本（從同一份 seed 複製），互不干擾。
- 時間相關測試使用 `clock.advance(minutes=...)` 模擬時間經過，不需要真的等待。
- 排程測試直接呼叫背景排程使用的 `sweep_once()`，**不經過任何 API 請求**，證明逾時釋出不依賴使用者開啟網頁。

最近一次結果：**71 passed**（`test_acceptance.py` 50 項、`test_member_a.py` 21 項）。

## 驗收測試對照（企畫書第十五章）

| 編號 | 情境 | 測試函式 | 驗證內容 | 結果 |
|---|---|---|---|---|
| T1 | 一人一席 | `test_T1_one_user_one_seat` | 中正 5 號 → 達賢 3 號：先回 `409 SWITCH_REQUIRED`（訊息含兩個座位名稱），確認後原座位釋出，最後只有一筆有效紀錄 | 通過 |
| T1b | 換座目標被搶 | `test_T1b_switch_rolls_back_when_target_taken` | 新座位已被占用時整筆交易回滾，原座位保留 | 通過 |
| T1c | 資料庫層一人一席 | `test_T1c_database_enforces_one_active_session` | 直接寫 SQL 也被唯一索引擋下 | 通過 |
| T2 | 禁止自我檢舉 | `test_T2_self_report_forbidden` | `403 SELF_REPORT`，檢舉數維持 0，`can_report=false` | 通過 |
| T2b | 資料庫層禁止自我檢舉 | `test_T2b_database_trigger_blocks_self_report` | 直接 INSERT 被觸發器擋下 | 通過 |
| T3 | 暫離未超時 | `test_T3_not_overdue` | 暫離 20 分鐘時檢舉 → `422 NOT_OVERDUE`，並回傳剩餘秒數 | 通過 |
| T3b | 使用中不可檢舉 | `test_T3b_cannot_report_occupied_seat` | `422 NOT_AWAY` | 通過 |
| T4 | 重複檢舉 | `test_T4_duplicate_report` | 第二次 `409 DUPLICATE_REPORT`，人數仍為 1，座位仍為 Away | 通過 |
| T5 | 雙人檢舉 | `test_T5_two_reports_flag_seat` | 第 2 人後轉為 Flagged，倒數 900 秒，原使用者收到通知 | 通過 |
| T5b | 待回座不可再檢舉 | `test_T5b_report_on_flagged_is_rejected` | 自我檢舉、重複檢舉優先判斷 | 通過 |
| T6 | 期限內返回 | `test_T6_return_within_deadline` | 10 分鐘後回座 → Occupied，違規 0，檢舉改為 `cleared`（保留紀錄） | 通過 |
| T7 | 逾時未返回 | `test_T7_auto_release_by_scheduler` | 16 分鐘後排程釋出，違規 +1，事後回座 `409 DEADLINE_PASSED`，違規不重複計算 | 通過 |
| T7b | 排程尚未執行時遲到回座 | `test_T7b_late_return_is_rejected_even_before_scheduler_runs` | 動作前先 sweep，不會因排程延遲而回座成功 | 通過 |
| T8 | 同時入座 | `test_T8_concurrent_sit_only_one_wins` | 兩條執行緒同時入座同一座位，重複 5 次，每次恰好一個 201、一個 `409 SEAT_TAKEN` | 通過 |
| T8b | 資料庫層防重複使用 | `test_T8b_database_blocks_double_booking` | 唯一索引擋下 | 通過 |
| T9 | 館員撤銷檢舉 | `test_T9_admin_revokes_flagged_report` | 撤銷 1 筆後低於門檻 → 回到 Away，之後不會被釋出，違規 0，留下館員紀錄 | 通過 |
| T9b | 釋出後撤銷 | `test_T9b_revoke_after_auto_release_voids_violation` | 違規標記為撤銷（不刪除），違規次數回到 0 | 通過 |
| T9c | 撤銷未達門檻的檢舉 | `test_T9c_revoke_pending_report_and_double_revoke` | 人數減少；重複撤銷 409 | 通過 |
| T10 | 未登入 | `test_T10_unauthenticated`（15 個 API） | 全部 `401 UNAUTHORIZED` | 通過 |
| T10b | 無效權杖 | `test_T10b_invalid_token` | 401 | 通過 |

## 其他自動化測試

| 測試 | 內容 |
|---|---|
| `test_admin_api_requires_admin_role` | 學生呼叫館員 API → 403 |
| `test_cannot_operate_other_users_session` | 不能暫離／回座／離座別人的座位 → `403 NOT_OWNER` |
| `test_away_timer_is_server_side_and_survives_reload` | 暫離 11:28 後重新取得資料，剩餘 18:32（由後端時間戳計算） |
| `test_overdue_seat_becomes_reportable_and_owner_notified` | 超過 30 分鐘：他人 `can_report=true`、本人 false、本人收到通知 |
| `test_leave_and_return_flows` | 狀態轉換錯誤處理、操作紀錄由新到舊、離座後他人可入座 |
| `test_libraries_are_isolated` | 五館名稱、座位數與 seed 數據一致、座位編號不重複、五館座位不重疊 |
| `test_admin_release_and_manual_violation` | 館員釋出並記違規 |
| `test_admin_cannot_sit` | 館員不能入座 |
| `test_qr_sit` | QR token 查詢與入座、無效 token 404 |
| `test_login_and_password_storage` | 錯誤密碼 401；資料庫只存 PBKDF2 雜湊 |
| `test_logout_invalidates_token` | 登出後權杖失效 |
| `test_profile_masks_student_no` | 學號部分遮蔽 |
| `test_statistics` | 統計報表數值與結構 |
| `test_crowd_rate_counts_only_people_present` | 人流量 = 使用中 ÷ 座位數；入座後上升、暫離後回落，使用率不變 |
| `test_dev_fast_forward` | 快轉工具僅限館員，快轉後可檢舉 |

## 成員 A：座位匯入與 QR token（`test_member_a.py`）

| 測試 | 內容 |
|---|---|
| `test_import_sample_csv_updates_layout_and_keeps_qr` | 匯入範例 CSV：位置與區域更新、QR token 不變、館別欄數更新、座位圖 API 立即反映、使用狀態不受影響 |
| `test_import_new_seat_gets_random_token_and_is_usable` | 新座位取得隨機 token、座位總數 +1、可以入座；館別可用完整名稱 |
| `test_import_swapping_positions` | 兩個座位互換位置不會撞到唯一限制 |
| `test_export_then_import_is_noop` | 匯出再匯入，資料完全不變 |
| `test_dry_run_writes_nothing` | 預覽模式不寫入 |
| `test_deactivate_missing_seats` | 停用未列出的座位：座位圖不顯示、入座 404、QR 404；重新列入即恢復 |
| `test_cannot_deactivate_seat_in_use` | 使用中的座位不能停用，整批不寫入 |
| `test_invalid_csv_is_rejected_without_changes`（7 種） | 編號重複、位置重複、館別不存在、非整數、非正數、編號空白、空檔案 → 報錯（含行號）且資料庫完全不變 |
| `test_missing_column` | 缺少欄位報錯 |
| `test_error_in_one_library_rolls_back_other_library` | 寫入階段某館失敗，其他館已處理的變更也一併回滾 |
| `test_position_conflict_with_unlisted_seat` | 與未列入 CSV 的座位位置衝突 → 整批回滾 |
| `test_cli` | 指令列匯出、預覽、錯誤時回傳 exit code 1 |
| `test_regen_qr_tokens` | 全部 token 更換且互不相同、不可預測格式、舊 token 404、新 token 可用 |
| `test_regen_qr_twice_gives_different_tokens` | 每次產生都不同 |
| `test_regen_qr_keeps_active_sessions` | 不影響使用中的座位 |

## 政大信箱驗證碼登入（`test_email_auth.py`）

| 測試 | 內容 |
|---|---|
| `test_only_nccu_google_mail_accepted`（6 種） | gmail、nccu.edu.tw、偽造網域、空白等 → 422，不寄信 |
| `test_new_user_signs_up_with_code` | 寄信內容、大小寫不分、第一次登入需姓名（不消耗嘗試次數）、建立學生帳號且無密碼、第二次登入免姓名 |
| `test_only_student_number_is_enough` | 只輸入學號自動補網域 |
| `test_existing_account_is_linked_by_student_number` | 113000001@ 綁定到測試學生 A |
| `test_code_is_single_use_and_hashed` | 資料庫只存雜湊；同一驗證碼不能用兩次 |
| `test_wrong_code_attempts_then_locked` | 剩餘次數 4→1，第 5 次鎖定，鎖定後正確驗證碼也無效 |
| `test_code_expires` | 10 分鐘後過期 |
| `test_resend_cooldown_and_old_code_invalidated` | 60 秒內重寄 429；重寄後舊驗證碼失效 |
| `test_hourly_limit` | 每小時 5 次上限 |
| `test_dev_code_only_in_demo_mode_without_smtp` | 只有「示範模式＋未設定 SMTP」才回傳驗證碼；正式模式未設定 SMTP → 503 |
| `test_smtp_delivery` / `test_smtp_failure_does_not_block_retry` | SMTP STARTTLS 寄送、真的寄信時不回傳驗證碼；寄信失敗 502 且不佔冷卻時間 |
| `test_password_login_only_in_demo_mode` | `DEMO_MODE=0` 時密碼登入 403 |
| `test_cannot_create_admin_and_email_is_unique` | 只會建立學生帳號；信箱唯一 |

## 前端走查（無頭 Edge 瀏覽器）

開發環境沒有 Node.js，因此沒有前端單元測試。以下流程使用無頭 Edge 截圖，對真實後端逐步點擊操作：

| 項目 | 結果 |
|---|---|
| 登入頁、測試帳號快速登入 | 正常 |
| 首頁五館卡片數字與 seed 一致 | 正常 |
| 座位圖顯示四種狀態（顏色＋文字＋邊框樣式）、檢舉人數徽章 | 正常 |
| 學生 A 點中正 5 號 → 確認入座 → 成功 | 正常 |
| 學生 A 點達賢 3 號 → 出現「你目前已經在中正圖書館 5 號座位，是否要釋出…」→ 確認 → 換座成功 | 正常 |
| 我的座位 → 暫離 → 顯示「暫離中，剩餘 29:55」 | 正常 |
| 操作紀錄顯示 入座 → 換座 → 入座 → 暫離（由新到舊） | 正常 |
| 館員快轉 31 分 → 學生 B 檢舉（1/2）→ 再開啟顯示「你已經檢舉過這個座位」且無檢舉按鈕 | 正常 |
| 學生 C 檢舉 → 學生 A 首頁出現「你的座位已經收到 2 位同學檢舉…」與 15:00 倒數、通知鈴鐺 2 則未讀 | 正常 |
| 館員檢舉詳細視窗（同座位所有檢舉、處理歷程、確認／撤銷按鈕） | 正常 |
| 統計報表（KPI、各館使用率、近 7 日入座次數、各館比較表） | 正常 |
| 手機寬度 390px：無水平捲動，座位可點擊，視窗改為底部抽屜 | 正常 |
| 淺色／深色模式 | 正常 |
| 背景排程：伺服器運作期間，seed 中到期的待回座座位自動轉為空位 | 正常 |

## 建議的人工測試清單（多帳號）

使用兩個不同瀏覽器（或一般＋無痕視窗）同時登入 A 與 B：

- [ ] A 入座後，B 的畫面在約 1 秒內自動更新為「使用中」（SSE）
- [ ] 重新整理頁面後暫離倒數不歸零
- [ ] 兩個視窗同時點同一個空位的「確認入座」，只有一人成功，另一人看到「此座位剛剛已被其他同學使用」
- [ ] 館員撤銷誤檢舉後，A 收到「誤檢舉已撤銷」通知
