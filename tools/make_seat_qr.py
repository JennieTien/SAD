"""產生座位 QR Code（PNG ＋ 可列印的 HTML 貼紙頁）。

QR Code 內容是 `<base-url>/#/seat/qr/<qr_token>`：
  - 手機內建相機掃描 → 開啟網址 →（未登入則先登入，登入後自動回來）→ 確認入座
  - 系統內「掃描入座」頁面掃描 → 解出 token → 同一個確認入座畫面
入座成功後畫面會顯示「入座成功」與暫離／返回座位／離座按鈕。

用法（在 SAD/ 目錄下執行）：
  python tools/make_seat_qr.py                              # 中正圖書館第一個空位，網址用本機區網 IP
  python tools/make_seat_qr.py --library zhongzheng --seats 1 2 3
  python tools/make_seat_qr.py --library commerce --all     # 整館（產生列印用 index.html）
  python tools/make_seat_qr.py --base-url https://seats.example.edu.tw --seats 12

輸出到 tools/qr_out/（可用 --out 修改）。需要套件：pip install "qrcode[pil]"

注意：執行 `python -m app.seed --regen-qr` 會重新產生 token，舊的 QR Code 會失效，需重新產生。
"""
from __future__ import annotations

import argparse
import html
import socket
import sqlite3
import sys
from pathlib import Path

try:
    import qrcode
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    sys.exit('缺少套件，請先執行：pip install "qrcode[pil]"')

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "backend" / "data" / "seats.db"
FONT_CANDIDATES = [
    "C:/Windows/Fonts/msjhbd.ttc", "C:/Windows/Fonts/msjh.ttc", "C:/Windows/Fonts/NotoSansTC-VF.ttf",
    "/System/Library/Fonts/PingFang.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]


def lan_ip() -> str:
    """取得本機區網 IP（手機與電腦連同一個 Wi-Fi 時，手機用這個位址連線）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # UDP connect 不會真的送封包，只是讓系統選出對外網卡
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def load_font(size: int):
    for p in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return None


def make_png(url: str, title: str, subtitle: str, path: Path) -> None:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=12, border=4)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    font_big, font_small = load_font(44), load_font(26)
    if font_big is None:  # 找不到中文字型就只輸出 QR 本身
        img.save(path)
        return
    w, h = img.size
    canvas = Image.new("RGB", (w, h + 130), "white")
    canvas.paste(img, (0, 0))
    d = ImageDraw.Draw(canvas)
    for text, font, y in ((title, font_big, h - 10), (subtitle, font_small, h + 52)):
        tw = d.textlength(text, font=font)
        d.text(((w - tw) / 2, y), text, fill="black", font=font)
    canvas.save(path)


def main() -> None:
    ap = argparse.ArgumentParser(description="產生座位 QR Code")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="座位資料庫（預設 backend/data/seats.db）")
    ap.add_argument("--base-url", help="系統網址，預設 http://<本機區網 IP>:8000")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--library", default="zhongzheng", help="圖書館 code 或 library_id（預設 zhongzheng）")
    ap.add_argument("--seats", nargs="*", help="座位編號；不給則取第一個目前沒人坐的座位")
    ap.add_argument("--all", action="store_true", help="產生整館所有座位")
    ap.add_argument("--out", default=str(ROOT / "tools" / "qr_out"))
    args = ap.parse_args()

    base = (args.base_url or f"http://{lan_ip()}:{args.port}").rstrip("/")
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    lib = conn.execute("SELECT * FROM library WHERE code = ? OR CAST(library_id AS TEXT) = ?",
                       (args.library, args.library)).fetchone()
    if not lib:
        codes = ", ".join(r["code"] for r in conn.execute("SELECT code FROM library ORDER BY sort_order"))
        sys.exit(f"找不到圖書館 {args.library!r}，可用：{codes}")

    q = "SELECT * FROM seat WHERE library_id = ? AND is_active = 1"
    if args.all:
        rows = conn.execute(q + " ORDER BY seat_id", (lib["library_id"],)).fetchall()
    elif args.seats:
        marks = ",".join("?" * len(args.seats))
        rows = conn.execute(q + f" AND seat_no IN ({marks}) ORDER BY seat_id",
                            (lib["library_id"], *args.seats)).fetchall()
        missing = set(args.seats) - {r["seat_no"] for r in rows}
        if missing:
            print(f"警告：找不到座位 {', '.join(sorted(missing))}", file=sys.stderr)
    else:
        rows = conn.execute(q + " AND seat_id NOT IN (SELECT seat_id FROM seat_session WHERE ended_at IS NULL)"
                            " ORDER BY seat_id LIMIT 1", (lib["library_id"],)).fetchall()
    if not rows:
        sys.exit("沒有符合的座位")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cards = []
    for r in rows:
        url = f"{base}/#/seat/qr/{r['qr_token']}"
        fname = f"{lib['code']}-{r['seat_no']}.png"
        title = f"{lib['name']}  {r['seat_no']} 號"
        make_png(url, title, "掃描 QR Code 入座", out / fname)
        cards.append(f'<figure><img src="{html.escape(fname)}" alt="{html.escape(title)} QR Code">'
                     f'<figcaption>{html.escape(url)}</figcaption></figure>')
        print(f"{title}\t{url}\t-> {out / fname}")

    (out / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8"><title>{html.escape(lib['name'])} 座位 QR Code</title>
<style>
  body {{ font-family: system-ui, "Microsoft JhengHei", sans-serif; margin: 16px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(6cm, 1fr)); gap: 12px; }}
  figure {{ margin: 0; padding: 8px; border: 1px dashed #999; text-align: center; break-inside: avoid; }}
  img {{ width: 100%; height: auto; }}
  figcaption {{ font-size: 9px; color: #666; word-break: break-all; }}
  @media print {{ h1, p {{ display: none; }} }}
</style></head><body>
<h1>{html.escape(lib['name'])} 座位 QR Code（{len(rows)} 張）</h1>
<p>網址：{html.escape(base)}　列印後剪下貼在座位桌面即可。</p>
<div class="grid">{''.join(cards)}</div>
</body></html>
""", encoding="utf-8")
    print(f"\n列印頁：{out / 'index.html'}")
    if base.startswith("http://") and "127.0.0.1" not in base and "localhost" not in base:
        print(f"手機測試：電腦用 `python -m uvicorn app.main:app --host 0.0.0.0 --port {args.port}` 啟動，"
              "手機連同一個 Wi-Fi 後用相機掃描。")


if __name__ == "__main__":
    main()
