"""產生 PWA 圖示（不需要 Pillow，只用標準函式庫）。

    python frontend/icons/make_icons.py

圖案與 icon.svg 相同：深藍底、白色書桌與椅背、黃色燈。
maskable 版本內容縮在中間 80% 安全區域內，讓 Android 裁成圓形或圓角方形時不會切到圖案。
"""
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLUE = (0x1D, 0x4F, 0x7C)
WHITE = (0xFF, 0xFF, 0xFF)
YELLOW = (0xF2, 0xC1, 0x4E)
SS = 4  # 超取樣倍率，用來做反鋸齒


def shapes(scale, offset, rounded):
    """回傳 (判斷函式, 顏色) 清單，座標系為 32x32（同 icon.svg）。後面的蓋過前面的。"""
    def to32(x, y):
        return (x - offset) / scale, (y - offset) / scale

    def bg(x, y):
        if not rounded:
            return True
        # 圓角 8/32
        r = 8 * scale
        size = 32 * scale
        cx = min(max(x, r), size - r)
        cy = min(max(y, r), size - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    def rect(x0, y0, x1, y1):
        return lambda x, y: (lambda u, v: x0 <= u < x1 and y0 <= v < y1)(*to32(x, y))

    def circle(cx, cy, r):
        return lambda x, y: (lambda u, v: (u - cx) ** 2 + (v - cy) ** 2 <= r * r)(*to32(x, y))

    return [
        (bg, BLUE),
        (rect(8, 21, 24, 24), WHITE),     # 桌面
        (rect(10, 12, 22, 20), WHITE),    # 椅背
        (circle(16, 8, 2.4), YELLOW),     # 燈
    ]


def render(size, maskable=False):
    if maskable:
        # 圖案縮到 70%，置中；背景鋪滿
        scale = size * 0.7 / 32
        offset = size * 0.15
        layers = shapes(scale, offset, rounded=False)
        layers[0] = (lambda x, y: True, BLUE)
    else:
        scale = size / 32
        offset = 0
        layers = shapes(scale, offset, rounded=True)

    rows = []
    for py in range(size):
        row = bytearray([0])  # filter: none
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(SS):
                for sx in range(SS):
                    x = px + (sx + 0.5) / SS
                    y = py + (sy + 0.5) / SS
                    color = None
                    for test, c in layers:
                        if test(x, y):
                            color = c
                    if color:
                        acc[0] += color[0]
                        acc[1] += color[1]
                        acc[2] += color[2]
                        acc[3] += 255
            n = SS * SS
            a = acc[3] / n
            if a:
                cov = acc[3] / 255
                row += bytes([round(acc[0] / cov), round(acc[1] / cov), round(acc[2] / cov), round(a)])
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    return png(size, size, b"".join(rows))


def png(w, h, raw):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


if __name__ == "__main__":
    targets = [
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("icon-maskable-512.png", 512, True),
        ("apple-touch-icon.png", 180, True),  # iOS 會自己加圓角，用滿版底色
    ]
    for name, size, maskable in targets:
        (HERE / name).write_bytes(render(size, maskable))
        print("wrote", name)
