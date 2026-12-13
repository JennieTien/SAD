# 測試文件

## 執行方式

```bash
cd backend
python -m pytest -v
```

- 每個測試使用一份獨立的資料庫副本（從同一份 seed 複製），互不干擾。
- 時間相關測試使用 `clock.advance(minutes=...)` 模擬時間經過，不需要真的等待。
- 排程測試直接呼叫背景排程使用的 `sweep_once()`，**不經過任何 API 請求**，證明逾時釋出不依賴使用者開啟網頁。

最近一次結果（2026-12-13）：**228 passed**（`test_acceptance.py` 52、`test_groups.py` 41、`test_member_a.py` 22、`test_email_auth.py` 19、`test_staff.py` 15、`test_extra_boundaries.py` 29、`test_extra_security.py` 42、`test_seat_cache.py` 8）。

2026-12-12 發現的已知問題 1～4 已於 2026-12-13 修正（見下方「已知問題」），原本 11 項 xfail 的重現測試已改為一般測試並全部通過。

> `test_away_timer_is_server_side_and_survives_reload` 偶爾會差 1 秒而失敗（測試期間真實時鐘跨過整秒），與功能無關，單獨重跑即通過。新的邊界測試（`test_extra_boundaries.py`）改用凍結時鐘，沒有這個問題。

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
| T5 | 一人檢舉即通知館員 | `test_T5_single_report_notifies_admin` | 座位維持暫離（可檢舉）不釋出；館員收到 `report_filed` 通知、使用者收到 `reported` 通知；其他同學 `can_report=false`，再檢舉 `409 ALREADY_REPORTED`；館員不可檢舉 | 通過 |
| T5b | 已檢舉座位的錯誤優先順序 | `test_T5b_report_on_reported_seat_is_rejected` | 自我檢舉、重複檢舉優先判斷 | 通過 |
| T5c | 不會自動釋出 | `test_no_automatic_release_without_admin` | 檢舉後經過 3 小時、排程執行，座位仍為暫離、違規 0 | 通過 |
| T6 | 館員處理前返回 | `test_T6_return_before_admin_confirms` | 回座 → Occupied，違規 0，檢舉改為 `cleared`；館員再確認 → `409 REPORT_NOT_PENDING` | 通過 |
| T7 | 館員確認後釋出 | `test_T7_admin_confirm_releases_seat` | 座位以 `admin_release` 結束、檢舉 `upheld`、違規 +1、檢舉人收到通知；事後回座 `409 SEAT_RELEASED`；重複確認 `409 ALREADY_CONFIRMED`；座位可被他人使用 | 通過 |
| T8 | 同時入座 | `test_T8_concurrent_sit_only_one_wins` | 兩條執行緒同時入座同一座位，重複 5 次，每次恰好一個 201、一個 `409 SEAT_TAKEN` | 通過 |
| T8b | 資料庫層防重複使用 | `test_T8b_database_blocks_double_booking` | 唯一索引擋下 | 通過 |
| T9 | 館員撤銷檢舉 | `test_T9_admin_revokes_report` | 座位維持暫離、違規 0，留下館員紀錄；其他同學可重新檢舉；已撤銷的檢舉不能再確認 | 通過 |
| T9b | 確認釋出後撤銷 | `test_T9b_revoke_after_confirm_voids_violation` | 違規標記為撤銷（不刪除），違規次數回到 0 | 通過 |
| T9c | 撤銷待處理的檢舉 | `test_T9c_revoke_pending_report_and_double_revoke` | 檢舉數歸 0；重複撤銷 409 | 通過 |
| T10 | 未登入 | `test_T10_unauthenticated`（15 個 API） | 全部 `401 UNAUTHORIZED` | 通過 |
| T10b | 無效權杖 | `test_T10b_invalid_token` | 401 | 通過 |

## 其他自動化測試

| 測試 | 內容 |
|---|---|
| `test_admin_api_requires_admin_role` | 學生呼叫館員 API → 403 |
| `test_cannot_operate_other_users_session` | 不能暫離／回座／離座別人的座位 → `403 NOT_OWNER` |
| `test_away_timer_is_server_side_and_survives_reload` | 暫離 11:28 後重新取得資料，剩餘 18:32（由後端時間戳計算） |
| `test_overdue_seat_becomes_reportable_and_owner_notified` | 超過 60 分鐘：他人 `can_report=true`、本人 false、本人收到通知 |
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

## 討論室揪團（`test_groups.py`）

活動日期一律使用「今天起第 10 天」：seed 的模擬預約只到第 7 天，時段一定空閒，結果可重現。排程測試直接呼叫 `group_sweep_once()`。

| 編號 | 情境 | 測試函式 | 驗證內容 | 結果 |
|---|---|---|---|---|
| T1 | 成功發起揪團 | `test_T1_create_group` | 201、招募中、發起人自動成為第一位團員（1 人）、系統推薦容量足夠的討論室、未成團不申請場地、沒有聊天室 | 通過 |
| T1b | 發起表單驗證 | `test_T1b_create_validation` | 人數、截止時間、開放時間、半點、時長、過去日期、容量不足、館別不符、空白名稱 → 422；館員 → 403 | 通過 |
| T2 | 其他使用者加入 | `test_T2_other_user_joins` | 人數 +1、發起人收到「有人加入」通知（含活動名稱與連結） | 通過 |
| T3 | 不能重複加入 | `test_T3_cannot_join_twice` | `409 ALREADY_JOINED`；資料庫 `UNIQUE (group_id, user_id)` 擋下 | 通過 |
| T4 | 達最低人數自動成團 | `test_T4_reaching_min_forms_group_and_chat` | 已成團、建立唯一聊天室、成員名單、場地為「已成團，待確認場地預約」、所有成員收到成團通知；成團後加入的成員使用同一聊天室 | 通過 |
| T4b | 資料庫層成團保護 | `test_T4b_database_guards_formation` | 人數不足改為已成團、未成團建聊天室、第二個聊天室、狀態倒退 → 觸發器／唯一限制擋下 | 通過 |
| T5 | 未達最低人數 | `test_T5_not_enough_members_no_group` | 未成團前聊天室 `409`；截止後排程改為「未成團」、不建群組、不申請場地、成員收到通知、不重複處理 | 通過 |
| T6 | 人數上限 | `test_T6_full_group_rejects_more` | 額滿後自動停止招募、通知成員、第 4 人 `409 GROUP_FULL`；資料庫觸發器擋下超額 INSERT | 通過 |
| T7 | 招募截止 | `test_T7_cannot_join_after_deadline` | 已成團但截止 → `RECRUITMENT_CLOSED`；招募中且截止 → 加入前先判定未成團 `GROUP_FAILED` | 通過 |
| T8 | 群組聊天 | `test_T8_members_can_chat` | 發送、順序、發送者、時間、`is_mine`、增量讀取、空白／超長訊息 422 | 通過 |
| T9 | 聊天紀錄保存 | `test_T9_chat_persists_after_reload_and_relogin` | 重新登入（新權杖）與新連線後訊息仍在，資料庫有紀錄 | 通過 |
| T10 | 活動結束保留紀錄 | `test_T10_history_kept_after_activity_ends` | 快轉 11 天後顯示「活動已結束」、聊天可讀、我的揪團仍列出；seed 的過去活動有 5 則訊息 | 通過 |
| T11 | 預約衝突 | `test_T11_room_double_booking_blocked` | 同討論室重疊時段 `409 ROOM_TIME_CONFLICT`、相鄰時段可以；資料庫觸發器擋下重疊的有效預約與揪團 | 通過 |
| T11b | 成團時再次確認場地 | `test_T11b_formation_rechecks_room` | 招募期間場地被他人預約 → 成團但場地「預約失敗」並通知，不假裝成功 | 通過 |
| T12 | 權限 | `test_T12_permissions` | 非成員看不到名單、不能讀寫聊天室（403）；館員不能讀聊天內容、不能加入；只有發起人能取消；學生不能用場地確認 API | 通過 |
| T12b | 未登入 | `test_T12b_unauthenticated`（12 個 API） | 全部 `401 UNAUTHORIZED` | 通過 |

其他：退出與重新加入、取消揪團（保留紀錄、聊天室唯讀、釋出場地）、館員確認／標示失敗並通知、截止前與活動前提醒只發一次、同一人同時段不能參加兩個揪團、推薦容量足夠中最小的討論室、兩人同時搶最後名額（重複 5 次，每次恰好一人成功）、座位功能不受影響。

前端以無頭 Edge（DevTools Protocol）走過：導覽列三個項目、尋找討論室（13 間、測試資料標示、依館別／人數／時段篩選）、揪團大廳、非成員聊天室鎖定、加入後自動成團、發送訊息與重新整理後保留、發起揪團表單與系統推薦、個人檔案「我的揪團」分類、通知連結、過去活動聊天紀錄、館員確認場地、手機 390px 無水平捲動、座位圖正常。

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

## 邊界值（`test_extra_boundaries.py`）

時鐘凍結（`clock.now` 固定，只隨 `clock.advance` 前進），可精確測到一秒之差。

| 測試 | 內容 | 結果 |
|---|---|---|
| `test_report_at_59_59_is_rejected_with_2_seconds_left` | 暫離 59:59：座位圖 `can_report=false`、倒數剩 1 秒；檢舉 `422 NOT_OVERDUE`、`remaining_seconds=2`（距離 60:01） | 通過 |
| `test_exactly_60_00_is_not_yet_reportable_on_any_path` | 剛好 60:00：座位圖、背景排程、檢舉 API、館別「可檢舉」統計都判定**尚未超時**；檢舉回 `422`、還需 1 秒 | 通過 |
| `test_60_01_is_reportable_on_every_path` | 60:01：三條路徑都判定可檢舉，檢舉成功 | 通過 |
| `test_sweep_boundary_and_no_duplicate_overdue_notice` | 60:00 排程不標記、60:01 標記；之後再跑不會重複通知 | 通過 |
| `test_away_again_restarts_the_timer` | 暫離 → 回座 → 再暫離，計時從第二次暫離重新開始 | 通過 |
| `test_overdue_then_return_then_away_needs_full_hour_again` | 超時後回座再暫離，需重新滿 60 分鐘；第二次超時再通知一次 | 通過 |
| `test_code_valid_at_9_59_expired_at_10_00` | 驗證碼 9:59 可用、10:00 失效 | 通過 |
| `test_resend_at_59s_rejected_at_60s_allowed` | 59 秒重寄 429（`retry_after=1`）、60 秒可重寄 | 通過 |
| `test_staff_lockout_lifts_after_10_minutes` | 館員端錯 5 次鎖定，9:59 仍鎖定、10:00 解除 | 通過 |
| `test_login_token_expires_after_ttl` | 登入權杖 11:59:59 有效、12:00:00 失效 | 通過 |
| `test_weird_qr_tokens_are_404_not_500`（7 種） | 空白、5000 字、SQL 字串、路徑穿越、中文、HTML、`%00` → 404／422，不會 500 | 通過 |
| `test_sit_with_missing_or_wrong_type_qr`（5 種） | 缺少 `qr_token`、空字串、null、數字、陣列 → 4xx | 通過 |
| `test_group_date_last_bookable_day_ok_next_day_rejected` | 可預約範圍最後一天可以、隔天 422 | 通過 |
| `test_group_end_not_after_start_rejected`（3 種） | 結束早於／等於開始、跨午夜 → 422 | 通過 |
| `test_group_member_range`（3 種） | 最低＝上限可以；最低 > 上限、最低 1 人 → 422 | 通過 |

## 安全性（`test_extra_security.py`）

| 測試 | 內容 | 結果 |
|---|---|---|
| `test_production_mode_disables_all_demo_features` | `DEMO_MODE=0`：快轉、重建資料、測試帳號登入、密碼登入全部拒絕；`/api/auth/methods` 回報關閉 | 通過 |
| `test_dev_tools_require_admin_even_in_demo_mode` | 示範模式下學生呼叫示範工具 403、未登入 401 | 通過 |
| `test_login_cookie_flags` / `test_staff_cookie_flags`（各 2 種） | Cookie 有 `HttpOnly`、`SameSite=Lax`；`COOKIE_SECURE=1` 才有 `Secure` | 通過 |
| `test_state_changing_api_rejects_get` | 寫入類 API 不接受 GET（避免跨站連結觸發） | 通過 |
| `test_cannot_mark_other_users_notification_read` | 不能把別人的通知標為已讀（404），也看不到 | 通過 |
| `test_students_cannot_reach_admin_or_staff_data` | 學生呼叫館員 API 403、管理員端 API 401 | 通過 |
| `test_qr_tokens_not_exposed_to_students` | 學生的館別與座位圖 API 不含 `qr_token`、不含他人姓名學號（只有館員 API 有） | 通過 |
| `test_qr_lookup_does_not_leak_owner_identity` | 用 QR 查座位不會看到使用者是誰 | 通過 |
| `test_lobby_search_injection`（7 種） | 搜尋字串含 SQL、`%`、`_`、HTML、emoji → 200，資料表完好 | 通過 |
| `test_numeric_params_reject_injection`（5 種） | 數字參數放入 SQL 字串 → 404／422 | 通過 |
| `test_bad_dates_are_422_not_500`（4 種） | 不合法日期 → 422 | 通過 |
| `test_xss_payload_stored_verbatim_and_returned_as_json` | 後端原樣保存、以 JSON 回傳；畫面跳脫由前端負責（見 `tools/xss_check.py`） | 通過 |
| `test_huge_integer_ids_are_4xx_not_500`（13 種） | 超過 64 位元的整數 ID／參數 → 統一格式的 `422 VALIDATION_ERROR`（原為 500，2026-12-13 修正） | 通過 |
| `test_unrelated_overflow_error_is_still_500` | 只有 SQLite 的整數溢位視為輸入錯誤；其他 `OverflowError` 仍回 500 並記錄，不會被掩蓋 | 通過 |

## 已知問題

| # | 嚴重度 | 問題 | 重現 | 狀態 |
|---|---|---|---|---|
| 1 | 低 | 整數 ID／參數超過 SQLite 64 位元範圍（例如 `99999999999999999999`）時，`sqlite3` 拋出 `OverflowError`，回傳純文字 500，不是統一的 `{"error": …}` 格式。影響 11 個 API（`/api/groups?library_id=`、`/api/groups/{id}`、`/api/sessions/{id}/away`、`/api/reports` 等） | `test_huge_integer_ids_are_4xx_not_500` | **已修正**（2026-12-13）：`main.py` 新增 `OverflowError` 處理，SQLite 整數溢位回 422 |
| 2 | 中（擴充性） | 中正館 1,308 個座位，`GET /api/libraries/{id}/seats` 單次約 30 ms；100 人同時請求時平均 5.4 秒、p95 7.5 秒（CPU／GIL 排隊）。前端每次收到 SSE `change` 都在 250 ms 後**所有人同時**重抓，尖峰時段會放大這個問題 | `tools/load_test.py`、`tests/test_seat_cache.py` | **已修正**（2026-12-13）：座位圖共用快取＋前端隨機延遲、背景分頁不重抓，見下方「效能」 |
| 3 | 中（部署） | `Dockerfile` 預設 `DEMO_MODE=1`；照 README 的 `docker run` 指令部署會開放測試帳號登入與快轉工具 | 閱讀 Dockerfile | **已修正**（2026-12-13）：映像檔預設 `DEMO_MODE=0`，展示需明確 `-e DEMO_MODE=1`；示範模式啟動時 log 顯示警告 |
| 4 | 中（部署） | 限流以 `request.client.host` 判斷 IP。照 README 的 Nginx 設定（未設定 `X-Forwarded-For`）部署時，所有人都會是 `127.0.0.1`：全校共用「每小時 20 次寄驗證碼」與「館員端錯 5 次鎖定」 | 實測 uvicorn 代理標頭（見下方） | **已修正**（2026-12-13）：README 的 Nginx 設定加上 `X-Forwarded-For $remote_addr`，後端只聽 127.0.0.1；Docker 說明 `FORWARDED_ALLOW_IPS` 與只綁 127.0.0.1 |
| 5 | 低（規格） | 規格寫「暫離**超過** 60 分鐘才可檢舉」，程式在剛好 60:00 就允許（`>=`）。三條判斷路徑彼此一致，只是和文字有一秒差異 | `test_exactly_60_00_is_not_yet_reportable_on_any_path` | **已修正**（2026-12-13）：依規格改為嚴格「超過」，60:01 起才可檢舉；座位圖、背景排程、館別統計、檢舉 API 一致 |

### 問題 4 的驗證（反向代理後的使用者 IP）

以真的 uvicorn（預設 `--proxy-headers`、只信任 127.0.0.1）實測寄驗證碼的「每 IP 每小時 20 次」限流：

| 情境 | 結果 |
|---|---|
| 模擬 Nginx：從 127.0.0.1 連線、帶 25 個不同的 `X-Forwarded-For` | 25 次都成功（每個 IP 各自計算） |
| 同一個 `X-Forwarded-For` 連續 25 次 | 20 次成功、第 21 次起 429 |
| 不受信任的來源偽造 25 個不同的 `X-Forwarded-For` | 20 次成功、5 次 429（偽造的標頭被忽略，無法繞過限流） |

## 效能、併發與 SSE（`tools/load_test.py`）

獨立腳本，不在 pytest 預設執行。以獨立資料庫啟動後端後執行（說明見檔案開頭）。

最近一次結果（2026-12-12，本機 Windows、單一 worker、100 位壓測使用者、100 條 SSE）：

| 項目 | 結果 |
|---|---|
| 基準：單人讀中正座位圖 | 平均 30 ms、p95 48 ms |
| 100 人同時搶同一座位 | 恰好 1 人成功、99 人 `409 SEAT_TAKEN` |
| 100 人同時完整流程（看館 → 座位圖 → 入座 → 暫離 → 回座 → 離座） | 0 個錯誤；座位圖平均 5.4 s／p95 7.5 s、入座平均 1.5 s／p95 3.3 s，全部完成 22 秒 |
| SSE 100 條連線 | 100 條都收到更新；延遲平均 0.75 s、最大 1.05 s（每秒輪詢一次） |
| SSE 100 條開著時讀座位圖 | 平均 31 ms，SSE 本身不拖慢 API |
| 資料庫不變條件 | 一人兩席 0、一位兩人 0；全程沒有 `database is locked` |

### 尖峰情境：修正前後比較（2026-12-13）

`load_test.py --only-herd`：1 次寫入後，100 人**同時**重抓中正座位圖（1,308 個座位）與個人資料，重複 3 輪；
這是前端收到 SSE 通知後的行為，而且不加前端的隨機延遲（最壞情況）。修正前的程式取自 git HEAD，兩者在同一台電腦、全新資料庫上依序執行。

| 指標 | 修正前 | 修正後 |
|---|---|---|
| 座位圖 平均 | 8,775 ms | 326 ms |
| 座位圖 p95 | 15,537 ms | 555 ms |
| 座位圖 最大 | 20,922 ms | 694 ms |
| 個人資料 `/api/me` 平均 | 2,733 ms | 474 ms |
| 100 人全部拿到座位圖（每輪平均） | 18.3 秒 | 1.1 秒 |
| 錯誤 | 0 | 0 |

修正內容：
- 後端：座位圖中與觀看者無關的部分，以（資料庫、`state_version`、目前秒數）為鍵只計算一次、所有人共用；每人只重新產生自己的座位與自己檢舉過的座位。輸出與原實作逐位元組相同（`tests/test_seat_cache.py`），任何寫入後即使在同一秒內也立刻看到新資料。
- 前端（`app.js`）：SSE 通知後加 0.25～1.5 秒隨機延遲把請求錯開；頁面在背景時不重抓，回到前景再同步一次。實測（一般瀏覽器 UA、SSE 連線）A 入座後 B 的座位圖在 1.4～2.5 秒內自動更新，每次變更只重抓 1 次。

## 前端 XSS（`tools/xss_check.py`）

把 `<img src=x onerror=alert(1)>`、`"><svg onload=alert(2)>`、`</textarea><script>alert(3)</script>` 寫入姓名、揪團名稱、說明、聊天訊息、檢舉補充說明、館員釋出原因、場地預約編號與備註，再用 Edge 開啟 17 個頁面（學生、館員後台、管理員端）。

最近一次結果（2026-12-12）：**17 / 17 通過**，沒有任何 alert、沒有產生注入元素，攻擊字串以純文字顯示。

## 前端走查（無頭 Edge 瀏覽器）

開發環境沒有 Node.js，因此沒有前端單元測試。以下流程使用無頭 Edge 截圖，對真實後端逐步點擊操作：

| 項目 | 結果 |
|---|---|
| 登入頁、測試帳號快速登入 | 正常 |
| 首頁五館卡片數字與 seed 一致 | 正常 |
| 座位圖顯示四種狀態（顏色＋文字＋邊框樣式）、檢舉人數徽章 | 正常 |
| 學生 A 點中正 5 號 → 只有「掃描 QR Code 入座」→ 開啟掃描畫面 → 掃描後入座 | 正常 |
| 點 1 號但掃描 3 號的 QR Code → 入座 3 號，並提示與選擇的座位不同 | 正常 |
| 學生 A 點達賢 3 號 → 出現「你目前已經在中正圖書館 5 號座位，是否要釋出…」→ 確認 → 換座成功 | 正常 |
| 我的座位 → 暫離 → 顯示「暫離中，剩餘 29:55」 | 正常 |
| 操作紀錄顯示 入座 → 換座 → 入座 → 暫離（由新到舊） | 正常 |
| 館員快轉 61 分 → 座位變為橘色「可檢舉」→ 學生 B 檢舉 → 再開啟顯示「已通報館員，等待處理」且無檢舉按鈕 | 正常 |
| 學生 A 首頁「我的座位」顯示「可檢舉」與紅色「你的座位已被同學檢舉」提醒；館員通知鈴鐺有新檢舉 | 正常 |
| 館員檢舉詳細視窗（處理歷程、「確認檢舉並釋出座位」／「撤銷誤檢舉」按鈕）→ 確認後座位釋出 | 正常 |
| 統計報表（KPI、各館使用率、近 7 日入座次數、各館比較表） | 正常 |
| 手機寬度 390px：無水平捲動，座位可點擊，視窗改為底部抽屜 | 正常 |
| 淺色／深色模式 | 正常 |

## 前端自動走查（Playwright + Edge，成員 B）

`tools/frontend_check.py` 用真的瀏覽器對執行中的後端逐步操作，並以 axe-core（Lighthouse Accessibility 使用的引擎）檢查無障礙。執行方式見檔案開頭說明。完整的前端測試案例表見 [FRONTEND.md §4](FRONTEND.md#4-前端測試案例表)。

最近一次結果：**89 / 89 通過**（2026-12-13 修正效能問題後重跑，手機 390×844 與桌機 1366×900）。2026-12-12 修正腳本兩處：登入頁表單改名為 `#emailForm`；逐區檢查改為先載入空白頁，避免只改 hash 時數到上一區的座位。

| 項目 | 結果 |
|---|---|
| 推薦空位與 `/api/libraries` 實際空位一致；「一鍵前往」開啟只看空位 | 通過 |
| 座位搜尋：`０１２號` 開啟 12 號；`９９９` 顯示「沒有此座位」 | 通過 |
| 座位視窗 Tab 焦點鎖定、Esc 關閉後焦點回到座位 | 通過 |
| 深色模式切換並於重新整理後保留 | 通過 |
| 拍照辨識：館員後台產生的 QR 圖片 → jsQR 解碼 → 導向入座確認頁 | 通過 |
| 手動輸入：非本系統內容有提示；其他主機的座位網址可導向 | 通過 |
| 無效 QR 顯示「重新掃描」；500 非 JSON 回應顯示中文訊息 | 通過 |
| 帳號選單方向鍵／Esc 操作 | 通過 |
| manifest 與 PWA 圖示可讀取 | 通過 |
| 商學院平面圖：233 個標記＝平面圖座位＝資料庫座位，標記與椅子位置偏差 < 0.1px，各狀態數量與統計一致 | 通過 |
| 平面圖點選座位、縮放、搜尋定位、重畫保留捲動位置、平面圖／列表切換並記住 | 通過 |
| 資料庫與平面圖不符時改用方格圖並提示重建 | 通過 |
| 手機開啟平面圖預設 80%、頁面無水平捲動、可點選座位 | 通過 |
| 首頁、座位頁 390px 無水平捲動 | 通過 |
| axe：登入、首頁、座位圖、座位視窗、深色座位圖、掃描頁、個人檔案、平面圖（桌機／手機）—— serious／critical 違規 0 | 通過 |
| 全程沒有 JavaScript 錯誤 | 通過 |

真機（iPhone Safari／Android Chrome）測試表見 [FRONTEND.md §7](FRONTEND.md#7-真機測試紀錄)，**尚待實測填寫**。

## 建議的人工測試清單（多帳號）

使用兩個不同瀏覽器（或一般＋無痕視窗）同時登入 A 與 B：

- [ ] A 入座後，B 的畫面在約 1 秒內自動更新為「使用中」（SSE）
- [ ] 重新整理頁面後暫離倒數不歸零
- [ ] 兩個視窗同時點同一個空位的「確認入座」，只有一人成功，另一人看到「此座位剛剛已被其他同學使用」
- [ ] 館員撤銷誤檢舉後，A 收到「誤檢舉已撤銷」通知

### 手機與真機（無法自動化）

- [ ] iPhone Safari：HTTP 下「拍照辨識」可入座；HTTPS 下可直接開相機掃描
- [ ] Android Chrome：同上；拒絕相機權限時顯示中文說明並可改用拍照辨識
- [ ] 用手機內建相機掃座位 QR Code → 開啟系統並導向入座確認
- [ ] 加到主畫面後以全螢幕開啟、圖示正確
- [ ] 390px 寬度下所有頁面沒有水平捲動，按鈕可點
- [ ] 開啟飛航模式 10 秒再關閉：畫面在 20 秒內自動同步（SSE 重連或定時同步）
- [ ] 手機鎖屏 5 分鐘後回來，暫離倒數仍正確
- [ ] 深色模式下座位四種狀態仍可分辨（顏色＋文字＋邊框）
