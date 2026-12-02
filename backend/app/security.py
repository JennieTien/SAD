"""密碼雜湊與登入權杖。僅使用 Python 標準函式庫。"""
import hashlib
import hmac
import secrets

PBKDF2_ITERATIONS = 120_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, iterations, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
    return hmac.compare_digest(digest.hex(), digest_hex)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    # 資料庫只存權杖雜湊，資料庫外洩也無法直接冒用登入
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mask_student_no(student_no: str) -> str:
    if len(student_no) <= 4:
        return student_no[0] + "*" * (len(student_no) - 1)
    return student_no[:3] + "*" * (len(student_no) - 5) + student_no[-2:]
