"""政大信箱（@g.nccu.edu.tw）驗證碼登入。

流程：輸入信箱 → 寄出 6 位數驗證碼 → 輸入驗證碼 → 登入（第一次登入時建立帳號）。
- 只接受 @g.nccu.edu.tw；驗證碼以 HMAC-SHA256 雜湊儲存，不存明文。
- 10 分鐘內有效、只能使用一次、錯誤 5 次即作廢；重新寄送間隔 60 秒，每小時每信箱 5 次、每 IP 20 次。
- 帳號對應：先以信箱尋找；找不到時，若信箱帳號（@ 前）等於既有學號且該帳號尚未綁定信箱，
  就綁定到該帳號；否則建立新的學生帳號（需要填姓名）。不會建立館員帳號。
"""
import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from . import clock, config, mailer
from .db import transaction
from .errors import ApiError

EMAIL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._+-]{0,62}[a-z0-9])?@" + re.escape(config.EMAIL_DOMAIN) + "$")
CODE_RE = re.compile(r"^\d{6}$")


def normalize_email(raw: str | None) -> str:
    email = (raw or "").strip().lower()
    if "@" not in email and email:
        email = f"{email}@{config.EMAIL_DOMAIN}"     # 只輸入學號時自動補上網域
    if not EMAIL_RE.match(email):
        raise ApiError(422, "INVALID_EMAIL", f"請使用政大 Google 帳號信箱（@{config.EMAIL_DOMAIN}）")
    return email


def _hash(email: str, code: str) -> str:
    return hmac.new(config.APP_SECRET.encode(), f"{email}:{code}".encode(), hashlib.sha256).hexdigest()


def _find_user(conn, email):
    user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if user:
        return user
    local = email.split("@")[0]
    return conn.execute("SELECT * FROM users WHERE lower(student_no) = ? AND email IS NULL", (local,)).fetchone()


def request_code(conn, raw_email: str, ip: str | None = None) -> dict:
    email = normalize_email(raw_email)
    if mailer.is_console() and not config.DEMO_MODE:
        raise ApiError(503, "MAIL_NOT_CONFIGURED", "系統尚未設定寄信伺服器，暫時無法寄送驗證碼，請聯絡管理員")
    now = clock.now()
    n = clock.iso(now)
    hour_ago = clock.iso(now - timedelta(hours=1))
    counted = "(result IS NULL OR result <> 'send_failed')"
    with transaction(conn):
        last = conn.execute(f"SELECT created_at FROM email_verification WHERE email = ? AND {counted} "
                            "ORDER BY verification_id DESC LIMIT 1", (email,)).fetchone()
        if last:
            wait = config.EMAIL_CODE_RESEND_SECONDS - int((now - clock.parse(last[0])).total_seconds())
            if wait > 0:
                raise ApiError(429, "RESEND_TOO_SOON", f"請等待 {wait} 秒後再重新寄送", retry_after=wait)
        sent = conn.execute(f"SELECT COUNT(*) FROM email_verification WHERE email = ? AND created_at > ? AND {counted}",
                            (email, hour_ago)).fetchone()[0]
        if sent >= config.EMAIL_CODE_MAX_PER_HOUR:
            raise ApiError(429, "TOO_MANY_REQUESTS", "這個信箱一小時內寄送太多次，請稍後再試")
        if ip:
            by_ip = conn.execute(f"SELECT COUNT(*) FROM email_verification WHERE request_ip = ? AND created_at > ? "
                                 f"AND {counted}", (ip, hour_ago)).fetchone()[0]
            if by_ip >= config.EMAIL_CODE_MAX_PER_IP_HOUR:
                raise ApiError(429, "TOO_MANY_REQUESTS", "寄送次數過多，請稍後再試")
        # 舊的驗證碼一律作廢，只有最新一組有效
        conn.execute("UPDATE email_verification SET consumed_at = ?, result = 'superseded' "
                     "WHERE email = ? AND consumed_at IS NULL", (n, email))
        code = f"{secrets.randbelow(10 ** 6):06d}"
        vid = conn.execute(
            "INSERT INTO email_verification(email, code_hash, created_at, expires_at, request_ip) VALUES (?, ?, ?, ?, ?)",
            (email, _hash(email, code), n, clock.iso(now + timedelta(minutes=config.EMAIL_CODE_TTL_MINUTES)), ip),
        ).lastrowid
        is_new = _find_user(conn, email) is None
    try:
        mailer.send_code(email, code)
    except mailer.MailError:
        with transaction(conn):
            conn.execute("UPDATE email_verification SET consumed_at = ?, result = 'send_failed' "
                         "WHERE verification_id = ?", (n, vid))
        raise ApiError(502, "MAIL_SEND_FAILED", "驗證碼寄送失敗，請稍後再試")
    res = {"email": email, "expires_in": config.EMAIL_CODE_TTL_MINUTES * 60,
           "resend_after": config.EMAIL_CODE_RESEND_SECONDS, "is_new_user": is_new,
           "delivery": "console" if mailer.is_console() else "email"}
    if mailer.is_console() and config.DEMO_MODE:
        res["dev_code"] = code      # 只有「未設定寄信＋示範模式」才回傳，方便本機測試
    return res


def verify_code(conn, raw_email: str, raw_code: str, name: str | None = None):
    """成功時回傳使用者資料列；失敗時拋出 ApiError（錯誤次數會先寫入資料庫再回應）。"""
    email = normalize_email(raw_email)
    code = (raw_code or "").strip()
    if not CODE_RE.match(code):
        raise ApiError(422, "INVALID_CODE_FORMAT", "驗證碼為 6 位數字")
    now = clock.now()
    n = clock.iso(now)
    error = None
    with transaction(conn):
        row = conn.execute("SELECT * FROM email_verification WHERE email = ? AND consumed_at IS NULL "
                           "ORDER BY verification_id DESC LIMIT 1", (email,)).fetchone()
        if not row:
            raise ApiError(400, "CODE_NOT_FOUND", "驗證碼無效或已使用，請重新取得驗證碼")
        user = _find_user(conn, email)
        clean_name = (name or "").strip()
        if user is None and not 1 <= len(clean_name) <= 30:
            # 不消耗嘗試次數：只是缺少資料
            raise ApiError(422, "NAME_REQUIRED", "第一次登入請填寫姓名（1～30 字）")
        if n >= row["expires_at"]:
            conn.execute("UPDATE email_verification SET consumed_at = ?, result = 'expired' WHERE verification_id = ?",
                         (n, row["verification_id"]))
            error = ApiError(400, "CODE_EXPIRED", "驗證碼已過期，請重新取得驗證碼")
        elif not hmac.compare_digest(row["code_hash"], _hash(email, code)):
            attempts = row["attempts"] + 1
            left = config.EMAIL_CODE_MAX_ATTEMPTS - attempts
            if left <= 0:
                conn.execute("UPDATE email_verification SET attempts = ?, consumed_at = ?, result = 'locked' "
                             "WHERE verification_id = ?", (attempts, n, row["verification_id"]))
                error = ApiError(429, "TOO_MANY_ATTEMPTS", "驗證碼錯誤次數過多，請重新取得驗證碼")
            else:
                conn.execute("UPDATE email_verification SET attempts = ? WHERE verification_id = ?",
                             (attempts, row["verification_id"]))
                error = ApiError(400, "INVALID_CODE", f"驗證碼錯誤，還可以再試 {left} 次", remaining_attempts=left)
        else:
            conn.execute("UPDATE email_verification SET consumed_at = ?, result = 'verified' WHERE verification_id = ?",
                         (n, row["verification_id"]))
            if user is None:
                student_no = email.split("@")[0]
                if conn.execute("SELECT 1 FROM users WHERE lower(student_no) = ?", (student_no,)).fetchone():
                    student_no = email            # 學號已被其他已綁定信箱的帳號使用：改以完整信箱當識別
                uid = conn.execute(
                    "INSERT INTO users(student_no, name, role, password_hash, created_at, email, email_verified_at) "
                    "VALUES (?, ?, 'student', NULL, ?, ?, ?)", (student_no, clean_name, n, email, n)).lastrowid
            else:
                uid = user["user_id"]
                conn.execute("UPDATE users SET email = ?, email_verified_at = ? WHERE user_id = ?", (email, n, uid))
            user = conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
    if error:
        raise error
    return user
