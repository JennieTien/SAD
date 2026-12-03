"""從圖書館平面圖自動擷取座位位置，產生前端座位圖與 seed 共用的 JSON。

    pip install pillow numpy scipy
    python tools/extract_floorplan.py commerce          # 讀 frontend/floorplans/commerce.png，產生 .json 與網頁用的 .webp
    python tools/extract_floorplan.py commerce --preview preview.png   # 另存標示結果供人工檢查

原理：平面圖中的椅子是咖啡色 (174,119,62) 小方塊，外框為深色線，所以每張椅子會是一塊獨立的
「咖啡色連通區域」。桌子同色但面積大得多，書架邊緣等細長條長寬比過大，都會被過濾掉。

輸出 frontend/floorplans/<code>.json：
  { "image": "...", "width": 2000, "height": 1404,
    "seats": [ { "no": "1", "zone": "北側靠窗座位", "x": 74, "y": 26, "w": 9, "h": 15 }, ... ] }
x, y 為椅子中心點（原圖像素），w, h 為椅子大小。座位編號依「區域順序 → 由上而下 → 由左而右」。

各館的區域劃分與排除範圍寫在下方 PLANS；換新平面圖時調整這裡即可。
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLOORPLAN_DIR = ROOT / "frontend" / "floorplans"

# 每館設定。座標皆為原圖像素 (x0, y0, x1, y1)，依序比對，第一個包含椅子中心的區域即為該座位的區域。
PLANS = {
    "commerce": {
        "title": "商學院圖書分館",
        "zones": [
            ("北側靠窗座位", (0, 0, 1000, 45)),
            ("西側靠牆座位", (0, 45, 50, 700)),
            ("中文書庫區（II）閱覽桌", (90, 200, 390, 275)),
            ("中文書庫區（I）閱覽桌", (460, 45, 800, 275)),
            ("西文書庫區閱覽桌", (140, 415, 400, 700)),
            ("研討室（一）旁閱覽桌", (460, 300, 545, 480)),
            ("長桌座位區", (555, 480, 615, 830)),
            ("寧靜閱讀區", (1340, 880, 1720, 1145)),
            ("現刊報紙區", (1040, 1130, 1430, 1320)),
            ("南側閱覽桌", (850, 1320, 1720, 1404)),
        ],
        # 不是座位但顏色相同的東西
        "exclude": [
            (265, 455, 305, 500),     # 沙發區中間的小圓桌
            (870, 1060, 1050, 1140),  # 「現刊及過期報紙區」橘色文字
        ],
    },
}

BROWN = (174, 119, 62)


def detect_chairs(img_path):
    import numpy as np
    from PIL import Image
    from scipy import ndimage as ndi

    a = np.asarray(Image.open(img_path).convert("RGB")).astype(int)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mask = ((abs(r - BROWN[0]) < 40) & (abs(g - BROWN[1]) < 35) & (abs(b - BROWN[2]) < 40)
            & (r > g + 30) & (g > b + 25))
    lab, n = ndi.label(mask)
    areas = ndi.sum(mask, lab, range(1, n + 1))
    chairs = []
    for s, area in zip(ndi.find_objects(lab), areas):
        if not 20 <= area <= 260:          # 太小是雜訊，太大是桌子
            continue
        y0, y1, x0, x1 = s[0].start, s[0].stop, s[1].start, s[1].stop
        w, h = x1 - x0, y1 - y0
        if min(w, h) < 4 or max(w, h) / min(w, h) > 4.0:   # 書架邊緣等細長條（窄椅子約 4x15，長寬比 3.75）
            continue
        chairs.append((x0, y0, x1, y1))
    return a.shape[1], a.shape[0], chairs


def inside(pt, rect):
    x, y = pt
    return rect[0] <= x < rect[2] and rect[1] <= y < rect[3]


def build(code, preview=None):
    plan = PLANS[code]
    # 擷取一定要用無損的 PNG（WebP／JPG 壓縮會讓顏色偏移）；網頁顯示則優先用較小的 WebP
    img = FLOORPLAN_DIR / f"{code}.png"
    if not img.exists():
        sys.exit(f"找不到 {img}")
    web = FLOORPLAN_DIR / f"{code}.webp"
    if not web.exists():
        from PIL import Image
        Image.open(img).save(web, quality=88, method=6)
    width, height, boxes = detect_chairs(img)
    zone_names = [z for z, _ in plan["zones"]]
    seats = []
    for x0, y0, x1, y1 in boxes:
        c = ((x0 + x1) / 2, (y0 + y1) / 2)
        if any(inside(c, e) for e in plan["exclude"]):
            continue
        zone = next((z for z, rect in plan["zones"] if inside(c, rect)), "其他閱覽座位")
        seats.append({"zone": zone, "x": round(c[0]), "y": round(c[1]), "w": x1 - x0, "h": y1 - y0})
    order = {z: i for i, z in enumerate(zone_names + ["其他閱覽座位"])}
    # 編號：區域順序 → 列（由上而下）→ 由左而右。
    # 同一區內依 y 排序後，與上一張椅子 y 相差 ROW_GAP 以內的歸為同一列（靠牆椅子常有幾 px 高低差）。
    ROW_GAP = 10
    numbered = []
    for z in order:
        group = sorted((s for s in seats if s["zone"] == z), key=lambda s: s["y"])
        rows, last_y = [], None
        for s in group:
            if last_y is None or s["y"] - last_y > ROW_GAP:
                rows.append([])
            rows[-1].append(s)
            last_y = s["y"]
        for row in rows:
            numbered += sorted(row, key=lambda s: s["x"])
    seats = numbered
    for i, s in enumerate(seats, 1):
        s["no"] = str(i)
    out = {
        "library": code, "title": plan["title"], "image": f"/floorplans/{web.name}",
        "width": width, "height": height,
        "zones": [z for z in order if any(s["zone"] == z for s in seats)],
        "seats": [{k: s[k] for k in ("no", "zone", "x", "y", "w", "h")} for s in seats],
    }
    dest = FLOORPLAN_DIR / f"{code}.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{dest.relative_to(ROOT)}：{len(seats)} 個座位")
    for z in out["zones"]:
        print(f"  {z}: {sum(1 for s in seats if s['zone'] == z)}")

    if preview:
        from PIL import Image, ImageDraw
        im = Image.open(img).convert("RGB")
        d = ImageDraw.Draw(im)
        for s in seats:
            d.rectangle((s["x"] - 9, s["y"] - 9, s["x"] + 9, s["y"] + 9), outline=(255, 0, 255), width=2)
            d.text((s["x"] - 6, s["y"] - 6), s["no"], fill=(0, 0, 0))
        im.save(preview)
        print("預覽：", preview)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("code", choices=sorted(PLANS))
    ap.add_argument("--preview")
    args = ap.parse_args()
    build(args.code, args.preview)
