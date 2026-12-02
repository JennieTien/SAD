"""集中管理系統設定。可用環境變數覆寫。"""
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent
FRONTEND_DIR = ROOT_DIR / "frontend"

# 資料庫檔案位置（SQLite）。測試時會以 monkeypatch 指向暫存檔。
DB_PATH = os.environ.get("SEAT_DB_PATH", str(BACKEND_DIR / "data" / "seats.db"))

# 核心商業規則參數
AWAY_LIMIT_MINUTES = 30        # 暫離上限，超過後才可被檢舉
RETURN_DEADLINE_MINUTES = 15   # 達雙人檢舉門檻後的回座期限
REPORT_THRESHOLD = 2           # 需要幾位不同學生檢舉才進入待回座

# 排程：每隔幾秒檢查逾時座位
SWEEP_INTERVAL_SECONDS = int(os.environ.get("SWEEP_INTERVAL_SECONDS", "5"))
ENABLE_SCHEDULER = os.environ.get("ENABLE_SCHEDULER", "1") == "1"

# 示範模式：開放測試帳號一鍵登入、QR 測試連結、時間快轉工具。正式上線請設為 0。
DEMO_MODE = os.environ.get("DEMO_MODE", "1") == "1"
# 啟動時若資料庫為空，自動執行 seed
AUTO_SEED = os.environ.get("AUTO_SEED", "1") == "1"

# 登入
COOKIE_NAME = "nccu_seat_token"
TOKEN_TTL_HOURS = 12
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"   # 部署於 HTTPS 時設為 1

# 統計報表使用的時區（台灣時間 UTC+8）
LOCAL_TZ_OFFSET_HOURS = 8
