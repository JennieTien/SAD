"""從圖書館平面圖自動擷取座位位置，產生前端座位圖與 seed 共用的 JSON。

    pip install pillow numpy scipy
    python tools/extract_floorplan.py commerce          # 讀 frontend/floorplans/commerce.png，產生 .json 與網頁用的 .webp
    python tools/extract_floorplan.py commerce --preview preview.png   # 另存標示結果供人工檢查

原理：平面圖中的椅子是咖啡色 (174,119,62) 小方塊，外框為深色線，所以每張椅子會是一塊獨立的
「咖啡色連通區域」。桌子同色但面積大得多，書架邊緣等細長條長寬比過大，都會被過濾掉。

輸出 frontend/floorplans/<code>.json：
  { "image": "...", "width": 2000, "height": 1404,
    "seats": [ { "no": "1", "zone": "北側靠窗座位", "x": 74, "y": 26, "w": 9, "h": 15 }, ... ],
    "schematic": { "outline", "rooms", "areas", "shelves", "tables", "labels" },
    "sections": [ { "id": "A", "name", "zones", "regions", "width", "height", "seats": [{no,x,y}], "schematic" }, ... ] }

sections 是分區（見 PLANS[code]["sections"]）：前端先讓使用者選區，再顯示該區自己的平面圖。

schematic 是前端畫「簡易示意圖」用的向量資料（座標同原圖像素）：
  - 書架、桌子：依顏色自動擷取（見 SHAPE_COLORS）；相鄰書架再合併成一塊（merge_shelves），讓圖面簡潔
  - 外牆輪廓、房間、區域名稱：線條與文字不易自動辨識，寫在 PLANS[code]["schematic"]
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
        # 簡易示意圖：依原圖量測的外牆、房間與文字（原圖像素座標）
        "schematic": {
            # 外牆內緣（L 形建築）
            "outline": [(8, 8), (998, 8), (998, 433), (608, 433), (608, 884), (1994, 884), (1994, 1396), (8, 1396)],
            # 房間：kind = seminar / service / stairs / room
            "rooms": [
                {"x": 540, "y": 8, "w": 188, "h": 199, "kind": "stairs", "label": "樓梯・電梯"},
                {"x": 528, "y": 322, "w": 229, "h": 105, "kind": "seminar", "label": "研討室（一）"},
                {"x": 8, "y": 690, "w": 350, "h": 203, "kind": "room", "label": "廁所・茶水間"},
                {"x": 8, "y": 893, "w": 342, "h": 157, "kind": "stairs", "label": "樓梯・電梯"},
                {"x": 8, "y": 1180, "w": 267, "h": 216, "kind": "room", "label": "辦公室"},
                {"x": 277, "y": 1218, "w": 245, "h": 178, "kind": "room", "label": "資訊教室"},
                {"x": 524, "y": 1218, "w": 251, "h": 178, "kind": "room", "label": "網路資源檢索室"},
                {"x": 483, "y": 890, "w": 617, "h": 113, "kind": "staff", "label": "館員工作區",
                 "path": [(483, 890), (1100, 890), (1100, 1003), (788, 1003), (788, 943), (483, 943)],
                 "label_at": (944, 950)},
                {"x": 1108, "y": 890, "w": 237, "h": 115, "kind": "stairs", "label": "樓梯"},
                {"x": 1713, "y": 888, "w": 281, "h": 110, "kind": "seminar", "label": "研討室（二）"},
                {"x": 528, "y": 972, "w": 257, "h": 103, "kind": "service", "label": "服務台",
                 "path": [(528, 972), (575, 972), (575, 1030), (785, 1030), (785, 1075), (528, 1075)],
                 "label_at": (680, 1052)},
            ],
            # 有底色的區域（不擋點選）
            "areas": [
                {"x": 1347, "y": 888, "w": 366, "h": 252, "kind": "quiet"},
            ],
            # 區域名稱
            "labels": [
                {"x": 226, "y": 202, "text": "中文書庫區（II）"},
                {"x": 912, "y": 66, "text": "中文書庫區（I）"},
                {"x": 215, "y": 412, "text": "西文書庫區"},
                {"x": 92, "y": 588, "text": "論文區", "size": 15},
                {"x": 1530, "y": 1072, "text": "寧靜閱讀區"},
                {"x": 963, "y": 1112, "text": "現刊及過期報紙區"},
                {"x": 1225, "y": 1062, "text": "閱報區", "size": 15},
                {"x": 1855, "y": 1024, "text": "合訂本區"},
                {"x": 328, "y": 1112, "text": "▲ 出入口", "size": 18, "kind": "entrance"},
                {"x": 1400, "y": 250, "text": "商學院圖書分館", "size": 40, "kind": "title"},
            ],
            # 服務台範圍內的同色物件不要再當成書架
            "shape_exclude": [(520, 965, 790, 1080), (235, 1075, 420, 1150)],   # 服務台、出入口紅色箭頭
        },
        # 分區：進入本館先選區域，再看該區的平面圖。
        # blocks：從原圖切出的範圍 src (x0, y0, x1, y1)，整塊平移到分區圖的 to (x, y)；
        # 同一塊內的座位、桌子、書架相對位置完全不變，塊與塊之間的空白則可以拿掉（比例不必還原）。
        # labels 為分區圖上的文字（分區圖座標）。
        "sections": [
            {
                "id": "A", "name": "個人座位區", "color": "purple",
                "desc": "沿北側窗邊、西側牆邊與中央長桌的單人座位",
                "zones": ["北側靠窗座位", "西側靠牆座位", "長桌座位區"],
                "blocks": [
                    {"src": (8, 8, 1000, 48), "to": (20, 20)},       # 北側靠窗一排
                    {"src": (8, 48, 52, 480), "to": (20, 60)},       # 西側靠牆一列（接在窗邊排下方，成 L 形）
                    {"src": (556, 486, 612, 826), "to": (520, 110)},  # 中央長桌
                ],
                "labels": [
                    {"x": 300, "y": 110, "text": "北側靠窗座位"},
                    {"x": 160, "y": 300, "text": "西側靠牆座位"},
                    {"x": 548, "y": 482, "text": "長桌座位區"},
                ],
            },
            {
                "id": "B", "name": "書庫閱覽區", "color": "pink",
                "desc": "中文、西文書庫之間的閱覽桌與研討室（一）旁座位",
                "zones": ["中文書庫區（II）閱覽桌", "中文書庫區（I）閱覽桌", "西文書庫區閱覽桌", "研討室（一）旁閱覽桌"],
                "blocks": [
                    {"src": (55, 48, 998, 430), "to": (20, 20)},
                    {"src": (55, 430, 545, 700), "to": (20, 402)},
                ],
                "labels": [
                    {"x": 191, "y": 174, "text": "中文書庫區（II）"},
                    {"x": 877, "y": 218, "text": "中文書庫區（I）", "vertical": True},
                    {"x": 180, "y": 384, "text": "西文書庫區"},
                    {"x": 57, "y": 560, "text": "論文區", "size": 15},
                ],
            },
            {
                "id": "C", "name": "寧靜閱讀區", "color": "green",
                "desc": "請保持安靜，適合長時間自習",
                "zones": ["寧靜閱讀區"],
                "blocks": [
                    {"src": (1340, 882, 1720, 1146), "to": (20, 20)},
                ],
                "labels": [{"x": 210, "y": 210, "text": "寧靜閱讀區"}],
            },
            {
                "id": "D", "name": "報刊閱覽區", "color": "red",
                "desc": "現刊及過期報紙區與南側窗邊閱覽桌",
                "zones": ["現刊報紙區", "南側閱覽桌"],
                "blocks": [
                    {"src": (860, 1146, 1720, 1398), "to": (20, 20)},
                ],
                "labels": [],
            },
        ],
    },
}

# 簡化示意圖：相鄰（間隙 ≤ SHELF_GAP）的書架合成一塊，但合併後的範圍不能蓋到座位（含 SEAT_PAD 邊距）
SHELF_GAP = 26
SEAT_PAD = 11


def merge_shelves(shelves, seats):
    """把一群書架合成一個方塊，讓底圖不那麼雜亂；會蓋到座位的群組維持一座一座。"""
    n = len(shelves)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def gap(a, b):
        dx = max(a["x"] - (b["x"] + b["w"]), b["x"] - (a["x"] + a["w"]), 0)
        dy = max(a["y"] - (b["y"] + b["h"]), b["y"] - (a["y"] + a["h"]), 0)
        return max(dx, dy)

    for i in range(n):
        for j in range(i + 1, n):
            # 閱報架（teal／orange）較零散，不併
            if shelves[i]["kind"] in ("orange", "teal") or shelves[j]["kind"] in ("orange", "teal"):
                continue
            if gap(shelves[i], shelves[j]) <= SHELF_GAP:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(shelves[i])

    def covers_seat(x0, y0, x1, y1):
        return any(x0 - SEAT_PAD < s["x"] < x1 + SEAT_PAD and y0 - SEAT_PAD < s["y"] < y1 + SEAT_PAD for s in seats)

    out = []
    for g in groups.values():
        x0 = min(r["x"] for r in g); y0 = min(r["y"] for r in g)
        x1 = max(r["x"] + r["w"] for r in g); y1 = max(r["y"] + r["h"] for r in g)
        if len(g) > 1 and not covers_seat(x0, y0, x1, y1):
            out.append({"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "kind": "stack"})
        else:
            out += [{**r, "kind": "shelf"} for r in g]
    out.sort(key=lambda r: (r["y"], r["x"]))
    return out


# 示意圖物件的顏色（原圖取樣）：(類別, 子類, RGB, 最小面積)
SHAPE_COLORS = [
    ("shelves", "blue", (1, 114, 194), 300),
    ("shelves", "red", (193, 0, 3), 300),
    ("shelves", "red", (173, 1, 25), 300),
    ("shelves", "green", (51, 132, 14), 300),
    ("shelves", "orange", (243, 140, 48), 300),
    ("shelves", "yellow", (255, 192, 51), 300),
    ("shelves", "teal", (84, 184, 199), 150),
    ("tables", "wood", (174, 119, 62), 261),
    ("sofas", "sofa", (227, 205, 178), 120),
]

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


def detect_shapes(img_path, exclude=()):
    """依顏色擷取書架、桌子、沙發，回傳 {類別: [{x,y,w,h,kind,round}]}。"""
    import numpy as np
    from PIL import Image
    from scipy import ndimage as ndi

    a = np.asarray(Image.open(img_path).convert("RGB")).astype(int)
    out = {"shelves": [], "tables": [], "sofas": []}
    for group, kind, (cr, cg, cb), min_area in SHAPE_COLORS:
        tol = 28
        mask = ((abs(a[..., 0] - cr) <= tol) & (abs(a[..., 1] - cg) <= tol) & (abs(a[..., 2] - cb) <= tol))
        # 書架、沙發：填補框線造成的小縫，讓一座書架／一張沙發是一塊。
        # 桌子不做：閉運算會把桌子和旁邊的椅子黏在一起。
        if group != "tables":
            mask = ndi.binary_closing(mask, iterations=1)
        lab, n = ndi.label(mask)
        if not n:
            continue
        areas = ndi.sum(mask, lab, range(1, n + 1))
        for s, area in zip(ndi.find_objects(lab), areas):
            if area < min_area:
                continue
            y0, y1, x0, x1 = s[0].start, s[0].stop, s[1].start, s[1].stop
            c = ((x0 + x1) / 2, (y0 + y1) / 2)
            if any(inside(c, e) for e in exclude):
                continue
            w, h = x1 - x0, y1 - y0
            fill = area / (w * h)
            if group == "shelves":
                if min(w, h) < 6:                            # 文字筆畫
                    continue
                # 書架是細長形；方形的是安全出口標誌、滅火器、出入口箭頭（閱報架較短，放寬）
                if max(w, h) / min(w, h) < (1.4 if kind == "teal" else 2.5):
                    continue
            item = {"x": int(x0), "y": int(y0), "w": int(w), "h": int(h), "kind": kind}
            if group == "tables" and 0.7 < fill < 0.83 and 0.85 < w / h < 1.18:   # 圓面積 / 外接方形 ≈ 0.785
                item["round"] = True                    # 圓桌
            out[group].append(item)
    for g in out.values():
        g.sort(key=lambda r: (r["y"], r["x"]))
    return out


# 分區圖重新排版：所有座位標記一樣大（SEAT_MARK），相鄰座位中心至少相距 SEAT_SPACE；
# 沒有座位的空間（書架、房間、走道）壓縮。只保留座位的上下左右相對位置，不維持真實比例。
SEAT_MARK = 30
SEAT_SPACE = 36


def _axis_map(seats, axis, other):
    """回傳把原座標映射到新座標的單調函數（x、y 軸各自計算）。

    做法：同一軸上相差 6px 以內的座位視為同一列／欄（對齊到同一條線）；
    兩張座位在「原本分得比較開的那一軸」上，新距離至少 SEAT_SPACE，所以任兩個標記都不會重疊；
    其餘空白（相鄰列之間沒有座位衝突的部分）只保留一半、最多 90px。
    """
    coords = sorted({st[axis] for st in seats})
    clusters = []
    for v in coords:
        if clusters and v - clusters[-1][-1] <= 6:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    centers = [sum(c) / len(c) for c in clusters]
    idx = {v: i for i, c in enumerate(clusters) for v in c}
    need = {}
    for a in seats:
        for b in seats:
            i, j = idx[a[axis]], idx[b[axis]]
            if i >= j:
                continue
            da, do = abs(a[axis] - b[axis]), abs(a[other] - b[other])
            if da >= do:                                   # 這一軸是兩座位主要分開的方向
                gap = SEAT_SPACE + min(max(0, da - 24) * 0.4, 28)   # 隔著桌子／走道的保留一點空間
                need[(i, j)] = max(need.get((i, j), 0), gap)
    new = [0.0] * len(centers)
    for j in range(1, len(centers)):
        v = new[j - 1] + min((centers[j] - centers[j - 1]) * 0.5, 90)
        for i in range(j):
            if (i, j) in need:
                v = max(v, new[i] + need[(i, j)])
        new[j] = v

    def ext(e):                     # 最外側座位以外的空間：30px 內照原比例，再往外壓縮
        return e if e <= 30 else 30 + (e - 30) * 0.3

    def f(v):
        if v <= centers[0]:
            return new[0] - ext(centers[0] - v)
        if v >= centers[-1]:
            return new[-1] + ext(v - centers[-1])
        for k in range(len(centers) - 1):
            if centers[k] <= v <= centers[k + 1]:
                t = (v - centers[k]) / (centers[k + 1] - centers[k])
                return new[k] + t * (new[k + 1] - new[k])

    def snap(v):                    # 座位：對齊到所屬列／欄的線上
        return new[idx[v]]
    return f, snap


def relayout(out_seats, shapes, floors, labels, margin=24):
    fx, sx = _axis_map(out_seats, "x", "y")
    fy, sy = _axis_map(out_seats, "y", "x")

    def box(r):
        x0, x1 = fx(r["x"]), fx(r["x"] + r["w"])
        y0, y1 = fy(r["y"]), fy(r["y"] + r["h"])
        return {**r, "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}

    seats2 = [{**st, "x": sx(st["x"]), "y": sy(st["y"])} for st in out_seats]
    shapes2 = {k: [box(r) for r in v] for k, v in shapes.items()}
    floors2 = [box(r) for r in floors]
    labels2 = [{**lb, "x": fx(lb["x"]), "y": fy(lb["y"])} for lb in labels]
    # 平移到左上角留 margin，並取整數
    x_min = min(min(r["x"] for r in floors2), min(st["x"] for st in seats2) - SEAT_MARK)
    y_min = min(min(r["y"] for r in floors2), min(st["y"] for st in seats2) - SEAT_MARK)
    dx, dy = margin - x_min, margin - y_min

    def rnd(r):
        x0, y0 = round(r["x"] + dx), round(r["y"] + dy)
        out = {**r, "x": x0, "y": y0}
        if "w" in r:
            out["w"] = round(r["x"] + r["w"] + dx) - x0
            out["h"] = round(r["y"] + r["h"] + dy) - y0
        return out

    seats2 = [rnd(st) for st in seats2]
    shapes2 = {k: [rnd(r) for r in v if r["w"] >= 2 and r["h"] >= 2] for k, v in shapes2.items()}
    for r in shapes2.get("rooms", []):
        if r["w"] < 24 * len(r.get("label", "")) or r["h"] < 50:
            r.pop("label", None)                 # 壓縮後放不下文字的房間不標名稱
    floors2 = [rnd(r) for r in floors2]
    labels2 = [rnd(lb) for lb in labels2]
    width = max(max(r["x"] + r["w"] for r in floors2), max(st["x"] for st in seats2) + SEAT_MARK) + margin
    height = max(max(r["y"] + r["h"] for r in floors2), max(st["y"] for st in seats2) + SEAT_MARK) + margin
    return seats2, shapes2, floors2, labels2, width, height


def union_outline(rects):
    """把幾個長方形合併後的外框描成多邊形（相連的長方形變成一個框，例如 L 形）。"""
    xs = sorted({v for r in rects for v in (r[0], r[2])})
    ys = sorted({v for r in rects for v in (r[1], r[3])})
    cov = {(i, j) for i in range(len(xs) - 1) for j in range(len(ys) - 1)
           if any(r[0] <= xs[i] and xs[i + 1] <= r[2] and r[1] <= ys[j] and ys[j + 1] <= r[3] for r in rects)}
    edges = {}
    for i, j in cov:                    # 順時針方向的邊界線段：起點 → 終點
        x0, x1, y0, y1 = xs[i], xs[i + 1], ys[j], ys[j + 1]
        if (i, j - 1) not in cov: edges[(x0, y0)] = (x1, y0)
        if (i + 1, j) not in cov: edges[(x1, y0)] = (x1, y1)
        if (i, j + 1) not in cov: edges[(x1, y1)] = (x0, y1)
        if (i - 1, j) not in cov: edges[(x0, y1)] = (x0, y0)
    polys = []
    while edges:
        start = next(iter(edges))
        poly, p = [start], edges.pop(start)
        while p != start:
            poly.append(p)
            p = edges.pop(p)
        # 去掉共線的中間點
        clean = [q for k, q in enumerate(poly)
                 if not ((poly[k - 1][0] == q[0] == poly[(k + 1) % len(poly)][0])
                         or (poly[k - 1][1] == q[1] == poly[(k + 1) % len(poly)][1]))]
        polys.append([list(q) for q in clean])
    return polys


def place_labels(labels, seats, floors, size_default=18, pad=12):
    """區域名稱不要壓到或貼著座位：重疊時在附近找一個空位置（離座位至少 pad px）。"""
    half = SEAT_MARK / 2 + pad
    seat_boxes = [(st["x"] - half, st["y"] - half, st["x"] + half, st["y"] + half) for st in seats]

    def box(x, y, lb):
        size = lb.get("size", size_default)
        n = len(lb["text"])
        w, h = (size * 1.4, size * n * 1.1) if lb.get("vertical") else (size * n * 1.1, size * 1.4)
        return (x - w / 2, y - h / 2, x + w / 2, y + h / 2)

    def hit(b, others):
        return any(b[0] < o[2] and o[0] < b[2] and b[1] < o[3] and o[1] < b[3] for o in others)

    bx0, by0 = min(f["x"] for f in floors), min(f["y"] for f in floors)
    bx1, by1 = max(f["x"] + f["w"] for f in floors), max(f["y"] + f["h"] for f in floors)

    def on_floor(b):            # 文字可以放在切塊之間的空白，只要在整區範圍內
        return bx0 + 6 <= b[0] and b[2] <= bx1 - 6 and by0 + 6 <= b[1] and b[3] <= by1 - 6

    placed = []
    out = []
    for lb in labels:
        best = None
        for r in range(0, 160, 4):                       # 由近到遠找：上下優先，再左右
            cands = [(0, -r), (0, r), (-r, 0), (r, 0), (-r, -r), (r, -r), (-r, r), (r, r)] if r else [(0, 0)]
            ok = next(((lb["x"] + dx, lb["y"] + dy) for dx, dy in cands
                       if on_floor(box(lb["x"] + dx, lb["y"] + dy, lb))
                       and not hit(box(lb["x"] + dx, lb["y"] + dy, lb), seat_boxes + placed)), None)
            if ok:
                best = ok
                break
        if best is None:
            continue            # 附近找不到夠寬的空白就不放（上方已有區域名稱），避免文字貼著座位
        placed.append(box(*best, lb))
        out.append({**lb, "x": round(best[0]), "y": round(best[1])})
    return out


def build_sections(plan, seats, sch):
    """依 PLANS[code]["sections"] 切出各區的平面圖（座標為分區圖自己的座標）。"""
    sections = []
    zone_of = {}
    for sec in plan.get("sections", []):
        for z in sec["zones"]:
            zone_of[z] = sec["id"]

    def clip(r, src):
        x0, y0 = max(r["x"], src[0]), max(r["y"], src[1])
        x1, y1 = min(r["x"] + r["w"], src[2]), min(r["y"] + r["h"], src[3])
        return (x0, y0, x1, y1) if x1 - x0 >= 12 and y1 - y0 >= 12 else None

    for sec in plan.get("sections", []):
        blocks = [(tuple(b["src"]), tuple(b["to"])) for b in sec["blocks"]]

        def move(x, y, src, to):
            return x - src[0] + to[0], y - src[1] + to[1]

        out_seats = []
        for st in seats:
            if zone_of.get(st["zone"]) != sec["id"]:
                continue
            blk = next(((src, to) for src, to in blocks if inside((st["x"], st["y"]), src)), None)
            if blk is None:
                sys.exit(f"{sec['id']} 區：{st['no']} 號座位 ({st['x']},{st['y']}) 不在任何 block 內")
            x, y = move(st["x"], st["y"], *blk)
            out_seats.append({"no": st["no"], "x": x, "y": y})

        shapes = {"rooms": [], "shelves": [], "tables": [], "areas": []}
        for src, to in blocks:
            for key in shapes:
                for r in sch.get(key, []):
                    cx, cy = r["x"] + r["w"] / 2, r["y"] + r["h"] / 2
                    # 桌子、書架以中心點判斷歸屬；房間、底色區域則裁切到範圍內
                    if key in ("shelves", "tables") and not inside((cx, cy), src):
                        continue
                    c = clip(r, src)
                    if not c:
                        continue
                    x0, y0 = move(c[0], c[1], src, to)
                    item = {k: v for k, v in r.items() if k not in ("x", "y", "w", "h", "path", "label_at")}
                    item.update({"x": x0, "y": y0, "w": c[2] - c[0], "h": c[3] - c[1]})
                    if key == "rooms" and (c[2] - c[0] < 90 or c[3] - c[1] < 40):
                        item.pop("label", None)          # 被裁得太小的房間不放文字
                    shapes[key].append(item)
        floors = [{"x": to[0], "y": to[1], "w": src[2] - src[0], "h": src[3] - src[1]} for src, to in blocks]
        out_seats, shapes, floors, labels, width, height = relayout(out_seats, shapes, floors, sec.get("labels", []))
        labels = place_labels(labels, out_seats, floors)
        sections.append({
            "id": sec["id"], "name": sec["name"], "desc": sec["desc"], "color": sec["color"],
            "zones": sec["zones"],
            # 總覽圖上可點選的範圍（原圖座標）；outlines 是合併後的外框，相連的切塊畫成一個框
            "regions": [list(src) for src, _ in blocks],
            "outlines": union_outline([src for src, _ in blocks]),
            "width": width, "height": height, "marker": SEAT_MARK,
            "seats": out_seats,
            "schematic": {"floors": floors, **shapes, "labels": labels},
        })
    missing = [st["no"] for st in seats if st["zone"] not in zone_of]
    if plan.get("sections") and missing:
        sys.exit(f"這些座位沒有分區：{missing}")
    return sections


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
    sch = dict(plan.get("schematic", {}))
    if sch:
        shapes = detect_shapes(img, sch.pop("shape_exclude", ()))
        sch["shelves"] = merge_shelves(shapes["shelves"], seats)
        sch["tables"] = shapes["tables"]          # 沙發不畫，減少雜訊
        sch["outline"] = [list(p) for p in sch["outline"]]
        for r in sch.get("rooms", []):
            if "path" in r:
                r["path"] = [list(p) for p in r["path"]]
            if "label_at" in r:
                r["label_at"] = list(r["label_at"])
    out = {
        "library": code, "title": plan["title"], "image": f"/floorplans/{web.name}",
        "width": width, "height": height,
        "zones": [z for z in order if any(s["zone"] == z for s in seats)],
        "seats": [{k: s[k] for k in ("no", "zone", "x", "y", "w", "h")} for s in seats],
    }
    if sch:
        out["schematic"] = sch
        if plan.get("sections"):
            out["sections"] = build_sections(plan, seats, sch)
    dest = FLOORPLAN_DIR / f"{code}.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{dest.relative_to(ROOT)}：{len(seats)} 個座位")
    for z in out["zones"]:
        print(f"  {z}: {sum(1 for s in seats if s['zone'] == z)}")
    if sch:
        print("  示意圖：", {k: len(sch[k]) for k in ("shelves", "tables", "rooms")})
        for sec in out.get("sections", []):
            print(f"  {sec['id']} {sec['name']}：{len(sec['seats'])} 個座位，{sec['width']}x{sec['height']}")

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
