"""寄送驗證碼信件。

- 設定 SMTP_HOST 時以 SMTP 寄出（STARTTLS 或 SMTPS）。
- 未設定時為開發模式：不寄信，信件放進 OUTBOX 並寫入伺服器 log，方便本機測試。

測試寄信設定：  python -m app.mailer --test 收件人@g.nccu.edu.tw
"""
import logging
import smtplib
from email.message import EmailMessage

from . import config

logger = logging.getLogger("seats.mail")

OUTBOX: list[dict] = []     # 開發模式「寄出」的信（測試會讀取）


class MailError(Exception):
    pass


def is_console() -> bool:
    return not config.SMTP_HOST


def build_message(to: str, code: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"[政大圖書館座位系統] 登入驗證碼 {code}"
    msg["From"] = config.SMTP_FROM or "no-reply@localhost"
    msg["To"] = to
    msg.set_content(
        f"你好：\n\n你的登入驗證碼是：{code}\n\n"
        f"驗證碼 {config.EMAIL_CODE_TTL_MINUTES} 分鐘內有效，只能使用一次。\n"
        "如果這不是你本人的操作，請忽略這封信，你的帳號不會有任何變更。\n\n"
        "政大圖書館座位共享與反佔位系統\n"
    )
    return msg


def send_code(to: str, code: str) -> None:
    msg = build_message(to, code)
    if is_console():
        OUTBOX.append({"to": to, "subject": msg["Subject"], "code": code, "body": msg.get_content()})
        logger.warning("（開發模式，未實際寄信）%s 的登入驗證碼：%s", to, code)
        return
    try:
        if config.SMTP_SSL:
            server = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=15)
        else:
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15)
            server.starttls()
        with server:
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        logger.error("寄送驗證碼失敗：%s", exc)
        raise MailError(str(exc)) from exc


def main():
    import argparse
    import secrets
    import sys

    parser = argparse.ArgumentParser(description="測試 SMTP 寄信設定（讀取 backend/.env 或環境變數）")
    parser.add_argument("--test", metavar="收件人", required=True, help="寄一封測試驗證碼信到這個信箱")
    args = parser.parse_args()
    if is_console():
        if config.SMTP_INCOMPLETE:
            print("backend/.env 的 SMTP_USER 或 SMTP_PASSWORD 還沒填，目前仍是開發模式，不會真的寄信。")
        else:
            print("尚未設定 SMTP_HOST（backend/.env），目前是開發模式，不會真的寄信。")
        sys.exit(1)
    print(f"SMTP：{config.SMTP_HOST}:{config.SMTP_PORT}（{'SSL' if config.SMTP_SSL else 'STARTTLS'}）")
    print(f"帳號：{config.SMTP_USER or '（未設定）'}　寄件人：{config.SMTP_FROM}　密碼：{'已設定' if config.SMTP_PASSWORD else '未設定'}")
    try:
        send_code(args.test, f"{secrets.randbelow(10 ** 6):06d}")
    except MailError as exc:
        msg = str(exc)
        print(f"寄送失敗：{msg}")
        if "535" in msg or "Username and Password not accepted" in msg:
            print("→ 帳號或應用程式密碼錯誤。Gmail 必須使用「應用程式密碼」（需先開啟兩步驟驗證），不能用一般登入密碼。")
        sys.exit(1)
    print(f"已寄出測試信到 {args.test}，請到收件匣（或垃圾郵件）確認。")


if __name__ == "__main__":
    main()
