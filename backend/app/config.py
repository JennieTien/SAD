"""集中管理系統設定。可用環境變數覆寫。"""
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent
FRONTEND_DIR = ROOT_DIR / "frontend"


def _load_dotenv(path: Path) -> None:
    """讀取 backend/.env（KEY=VALUE，# 開頭為註解）。已存在的環境變數優先，不會被覆蓋。
    .env 存放 SMTP 密碼等機密，已列入 .gitignore，請勿提交。測試時設定 SEAT_IGNORE_DOTENV=1 略過。"""
    if os.environ.get("SEAT_IGNORE_DOTENV") == "1" or not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key and value:
            os.environ.setdefault(key, value)


_load_dotenv(BACKEND_DIR / ".env")

# 資料庫檔案位置（SQLite）。測試時會以 monkeypatch 指向暫存檔。
DB_PATH = os.environ.get("SEAT_DB_PATH", str(BACKEND_DIR / "data" / "seats.db"))

# 核心商業規則參數
AWAY_LIMIT_MINUTES = 60        # 暫離上限（1 小時），超過後座位變為「可檢舉」
# 檢舉流程：1 位同學檢舉即通知館員，館員收走物品並確認後才釋出座位（記違規一次）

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

# ---- 圖書館管理員端（/staff/）：共用帳號 ----
# 帳密只從環境變數（或 backend/.env）讀取，不寫在程式碼裡；兩者任一未設定時，管理員端無法登入。
STAFF_USERNAME = os.environ.get("STAFF_USERNAME", "")
STAFF_PASSWORD = os.environ.get("STAFF_PASSWORD", "")
STAFF_COOKIE_NAME = "nccu_staff_token"     # 與學生端 cookie 分開，兩邊可在同一個瀏覽器同時登入
STAFF_TOKEN_TTL_HOURS = 12
STAFF_LOGIN_MAX_FAILURES = 5               # 同一 IP 在 STAFF_LOGIN_LOCK_MINUTES 內最多輸入錯誤次數
STAFF_LOGIN_LOCK_MINUTES = 10

# ---- 政大信箱驗證碼登入 ----
EMAIL_DOMAIN = "g.nccu.edu.tw"
EMAIL_CODE_TTL_MINUTES = 10          # 驗證碼有效時間
EMAIL_CODE_RESEND_SECONDS = 60       # 同一信箱重新寄送間隔
EMAIL_CODE_MAX_ATTEMPTS = 5          # 同一組驗證碼最多輸入錯誤次數
EMAIL_CODE_MAX_PER_HOUR = 5          # 同一信箱每小時最多寄送次數
EMAIL_CODE_MAX_PER_IP_HOUR = 20      # 同一 IP 每小時最多寄送次數
# 驗證碼雜湊用的密鑰。正式環境請設定固定值；未設定時每次啟動隨機產生（重啟後舊驗證碼失效）
APP_SECRET = os.environ.get("APP_SECRET") or os.urandom(32).hex()

# 寄信（SMTP）。未設定 SMTP_HOST 時為「開發模式」：不寄信，驗證碼寫入伺服器 log，
# 並且只在 DEMO_MODE=1 時顯示在登入畫面；DEMO_MODE=0 又沒有 SMTP 時拒絕寄送。
# 例：政大 Google 帳號可用 smtp.gmail.com:587 + 應用程式密碼。
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_INCOMPLETE = False
if SMTP_HOST.lower() == "smtp.gmail.com":
    SMTP_PASSWORD = SMTP_PASSWORD.replace(" ", "")   # Gmail 應用程式密碼顯示時有空格，實際不含空格
    if not (SMTP_USER and SMTP_PASSWORD):
        # 還沒填好帳號密碼：維持開發模式，避免登入因寄信失敗而無法使用
        SMTP_HOST, SMTP_INCOMPLETE = "", True
SMTP_FROM = os.environ.get("SMTP_FROM", "") or SMTP_USER
SMTP_SSL = os.environ.get("SMTP_SSL", "0") == "1"           # 1 = SMTPS（通常 port 465）；0 = STARTTLS

# 統計報表使用的時區（台灣時間 UTC+8）
LOCAL_TZ_OFFSET_HOURS = 8

# ---- 討論室揪團 ----
# 討論室資料來源：mock = 資料庫中的測試資料（尚未串接政大討論室預約系統）
ROOM_DATA_SOURCE = os.environ.get("ROOM_DATA_SOURCE", "mock")
ROOM_OPEN_TIME = "08:00"            # 討論室開放時間（台灣時間）
ROOM_CLOSE_TIME = "22:00"
ROOM_SLOT_MINUTES = 30              # 時段單位：開始／結束時間必須是整點或半點
ROOM_BOOKING_WINDOW_DAYS = 14       # 可預約今天起 14 天內
GROUP_MIN_DURATION_MINUTES = 60
GROUP_MAX_DURATION_MINUTES = 240
GROUP_MAX_MEMBERS_LIMIT = 24          # 借用要點中最大的討論室（達賢 814）為 5–24 人
GROUP_DEADLINE_REMINDER_MINUTES = 60   # 招募截止前多久提醒
GROUP_ACTIVITY_REMINDER_MINUTES = 60   # 活動開始前多久提醒
