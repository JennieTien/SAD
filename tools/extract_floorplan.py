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
    "zhongzheng": {
        "title": "中正圖書館",
        # 多樓層：每層一張平面圖（座標為原圖像素）。進入本館先選樓層與區域，再看該區的平面圖。
        # zones 依序比對（第一個包含座位的範圍），同名的範圍可以有好幾個；sections 的 blocks 省略時自動用該區座位的範圍。
        # labels 是樓層總覽圖上的文字。座位編號整館連續：B1 → 2F → 3F → 4F，各層依分區（A、B…）→ 由上而下 → 由左而右。
        "floors": [
            {
                "id": "B1", "name": "B1", "image": "zhongzheng-b1.png", "detector": "cells",
                "desc": "地下一樓閱讀區，座位多、鄰近閉架書庫",
                "colors": [(104, 78, 140), (152, 162, 72), (240, 122, 78)],   # 紫、綠、橘色座位格
                # 分隔線不明顯、黏在一起的格子：(範圍, 格數)。弧形桌 A121～A122、斜放的 BH03～BH04
                "splits": [((850, 1545, 945, 1630), 2), ((990, 405, 1030, 440), 2)],
                "zones": [
                    ("B1 東北閱讀區", (940, 330, 1035, 490)),      # 斜放的 BH 座位
                    ("B1 北側閱讀區", (480, 440, 1035, 935)),
                    ("B1 東北閱讀區", (1035, 330, 2000, 935)),
                    ("B1 南側閱讀區", (895, 1360, 925, 1410)),   # 跨界的那張桌子整張歸南側
                    ("B1 東側閱讀區", (900, 935, 2000, 1480)),
                    ("B1 南側閱讀區", (0, 1300, 2000, 2000)),
                ],
                "labels": [
                    {"x": 710, "y": 1130, "text": "中庭", "size": 40, "kind": "garden"},
                    {"x": 300, "y": 900, "text": "閉架書庫", "size": 40, "vertical": True},
                    {"x": 1170, "y": 1785, "text": "閉架書庫", "size": 34},
                ],
                "sections": [
                    {"label": "A", "name": "北側閱讀區", "color": "purple", "zones": ["B1 北側閱讀區"],
                     "desc": "平面圖上紫色的 C 座位，含 CS、AH 靠牆座位"},
                    {"label": "B", "name": "東北閱讀區", "color": "green", "zones": ["B1 東北閱讀區"],
                     "desc": "平面圖上綠色的 B 座位，含 BS、BH 靠牆座位"},
                    {"label": "C", "name": "東側閱讀區", "color": "red", "zones": ["B1 東側閱讀區"],
                     "desc": "中庭東側的 A 座位與 AH 靠窗座位"},
                    {"label": "D", "name": "南側閱讀區", "color": "pink", "zones": ["B1 南側閱讀區"],
                     "desc": "中庭南側、置物櫃旁的座位"},
                ],
            },
            {
                "id": "2F", "name": "2F", "image": "zhongzheng-2f.png", "detector": "tables",
                "desc": "期刊樓層：中西文過刊、現刊與報紙",
                # 斜放的桌子偵測不到，椅子位置直接寫在這裡（原圖像素）
                "extra_seats": [(173, 1534), (188, 1549), (154, 1554), (169, 1568),
                                (128, 1579), (143, 1594), (108, 1598), (123, 1614),
                                (384, 1848), (374, 1858), (364, 1867), (402, 1867), (393, 1876), (384, 1886)],
                "extra_tables": [{"x": 158, "y": 1538, "w": 26, "h": 26}, {"x": 113, "y": 1583, "w": 26, "h": 26},
                                 {"x": 370, "y": 1853, "w": 26, "h": 26}],
                "zones": [
                    ("2F 西北閱覽區", (0, 0, 340, 888)),
                    ("2F 東北閱覽區", (1090, 0, 2000, 888)),
                    ("2F 北側閱覽區", (340, 0, 1090, 888)),
                    ("2F 北側閱覽區", (500, 888, 1090, 915)),     # 中庭北側那排桌子下方的椅子
                    ("2F 西側閱覽區", (0, 888, 500, 1510)),
                    ("2F 南側閱覽區", (210, 1510, 2000, 1625)),
                    ("2F 西南閱覽區", (0, 1510, 2000, 2000)),
                ],
                "labels": [
                    {"x": 710, "y": 1120, "text": "中庭", "size": 40, "kind": "garden"},
                    {"x": 455, "y": 655, "text": "英文過刊區", "size": 30},
                    {"x": 860, "y": 655, "text": "中文過刊區", "size": 30},
                    {"x": 740, "y": 1425, "text": "現刊區", "size": 30},
                    {"x": 660, "y": 1705, "text": "其他語文過刊區", "size": 30},
                    {"x": 1200, "y": 1730, "text": "非書資料區", "size": 30},
                ],
                "sections": [
                    {"label": "A", "name": "西北閱覽區", "color": "purple", "zones": ["2F 西北閱覽區"],
                     "desc": "英文過刊區西側的閱覽桌"},
                    {"label": "B", "name": "北側閱覽區", "color": "blue", "zones": ["2F 北側閱覽區"],
                     "desc": "英文、中文過刊區北側與中庭北側的閱覽桌"},
                    {"label": "C", "name": "東北閱覽區", "color": "pink", "zones": ["2F 東北閱覽區"],
                     "desc": "日韓文過刊區旁的閱覽桌"},
                    {"label": "D", "name": "西側閱覽區", "color": "green", "zones": ["2F 西側閱覽區"],
                     "desc": "中庭西側一整排閱覽桌"},
                    {"label": "E", "name": "南側閱覽區", "color": "red", "zones": ["2F 南側閱覽區"],
                     "desc": "現刊區與其他語文過刊區之間的閱覽桌"},
                    {"label": "F", "name": "西南閱覽區", "color": "amber", "zones": ["2F 西南閱覽區"],
                     "desc": "西南角英文過刊區旁的閱覽桌"},
                ],
            },
            {
                "id": "3F", "name": "3F", "image": "zhongzheng-3f.png", "detector": "tables",
                "desc": "中文圖書與參考書樓層",
                "zones": [
                    ("3F 西北閱覽區", (0, 0, 330, 900)),
                    ("3F 東北閱覽區", (1090, 0, 2000, 900)),
                    ("3F 北側閱覽區", (330, 0, 1090, 900)),
                    ("3F 東側閱覽區", (900, 900, 2000, 1500)),
                    ("3F 南側閱覽區", (320, 1500, 2000, 2000)),
                    ("3F 西南閱覽區", (0, 1500, 320, 2000)),
                ],
                "labels": [
                    {"x": 710, "y": 1130, "text": "中庭", "size": 40, "kind": "garden"},
                    {"x": 700, "y": 690, "text": "中文圖書區", "size": 34},
                    {"x": 620, "y": 1640, "text": "中文圖書區", "size": 34},
                    {"x": 260, "y": 1230, "text": "中文圖書區", "size": 26},
                    {"x": 175, "y": 1905, "text": "套書區", "size": 26},
                ],
                "sections": [
                    {"label": "A", "name": "西北閱覽區", "color": "purple", "zones": ["3F 西北閱覽區"],
                     "desc": "中文圖書區西側的閱覽桌"},
                    {"label": "B", "name": "北側閱覽區", "color": "blue", "zones": ["3F 北側閱覽區"],
                     "desc": "中文參考書區前一整排閱覽桌"},
                    {"label": "C", "name": "東北閱覽區", "color": "pink", "zones": ["3F 東北閱覽區"],
                     "desc": "大本書區旁的閱覽桌"},
                    {"label": "D", "name": "東側閱覽區", "color": "green", "zones": ["3F 東側閱覽區"],
                     "desc": "中庭東側閱覽桌，鄰近漫畫區"},
                    {"label": "E", "name": "南側閱覽區", "color": "red", "zones": ["3F 南側閱覽區"],
                     "desc": "中文圖書區南側一整排閱覽桌"},
                    {"label": "F", "name": "西南閱覽區", "color": "amber", "zones": ["3F 西南閱覽區"],
                     "desc": "套書區旁的閱覽桌"},
                ],
            },
            {
                "id": "4F", "name": "4F", "image": "zhongzheng-4f.png", "detector": "tables",
                "desc": "西文圖書樓層，北側有研究小間",
                "zones": [
                    ("4F 西側研究小間區", (0, 0, 707, 1000)),
                    ("4F 東側研究小間區", (707, 0, 2000, 1000)),
                    ("4F 南側閱覽區", (0, 1000, 2000, 2000)),
                ],
                "labels": [
                    {"x": 710, "y": 1180, "text": "中庭", "size": 40, "kind": "garden"},
                    {"x": 650, "y": 790, "text": "西文圖書區", "size": 34},
                    {"x": 650, "y": 1560, "text": "西文圖書區", "size": 30},
                    {"x": 225, "y": 1710, "text": "閉架書庫", "size": 34},
                    {"x": 1175, "y": 1710, "text": "閉架書庫", "size": 34},
                ],
                "sections": [
                    {"label": "A", "name": "西側研究小間區", "color": "purple", "zones": ["4F 西側研究小間區"],
                     "desc": "研究小間 405～420 前的閱覽桌"},
                    {"label": "B", "name": "東側研究小間區", "color": "green", "zones": ["4F 東側研究小間區"],
                     "desc": "研究小間 426～441 前的閱覽桌"},
                    {"label": "C", "name": "南側閱覽區", "color": "red", "zones": ["4F 南側閱覽區"],
                     "desc": "西文圖書區南側的閱覽桌"},
                ],
            },
        ],
    },
    "social": {
        "title": "綜院圖書館",
        # 多樓層（B1、1F、2F），座標為原圖像素。椅子用樣板比對找（同一個椅子圖示轉不同方向），圓桌另外找白色圓形。
        # blank：圖例、標題等不是平面圖的部分，先塗白再偵測。座位編號整館連續：B1 → 1F → 2F。
        "chair_templates": [
            {"image": "social-1f.png", "box": (626, 130, 642, 152), "thr": 0.6, "scales": (0.75, 0.9, 1.0, 1.25)},  # 一般椅子
            {"image": "social-1f.png", "box": (875, 857, 890, 883), "thr": 0.6, "dark": True},                    # 電腦區深灰實心椅
        ],
        "floors": [
            {
                "id": "B1", "name": "B1", "image": "social-b1.png", "detector": "template",
                "desc": "期刊合訂本與中文書庫，書庫間的閱覽桌",
                "dark_walls": True, "courtyard": False, "top": 0,
                "blank": [(690, 720, 1130, 1090), (1650, 1100, 1870, 1160), (1290, 1160, 1700, 1225), (0, 1380, 2000, 1552)],
                "exclude": [(572, 676, 598, 700)],     # 書架角，不是椅子
                # 緊貼桌緣或書架的椅子比對分數不夠（約 0.55，門檻再低會誤判書架角）：直接寫位置
                "extra_seats": [(694, 551), (694, 581), (694, 611), (694, 641),
                                (811, 522), (811, 552), (811, 582), (811, 612), (811, 642),
                                (1104, 530), (1104, 620)],
                "zones": [
                    ("B1 西北閱覽區", (220, 260, 620, 312)),
                    ("B1 中央閱覽區", (640, 495, 885, 665)),
                    ("B1 中央閱覽區", (1035, 500, 1120, 645)),
                    ("B1 東北閱覽區", (1035, 255, 1120, 450)),
                    ("B1 東北閱覽區", (1435, 270, 1525, 400)),
                    ("B1 德法俄文期刊室", (1305, 815, 1405, 890)),
                ],
                "labels": [
                    {"x": 1270, "y": 350, "text": "中文書庫", "size": 30},
                    {"x": 385, "y": 800, "text": "期刊合訂本", "size": 30},
                    {"x": 1420, "y": 760, "text": "德法俄文期刊", "size": 22},
                ],
                "sections": [
                    {"label": "A", "name": "西北閱覽區", "color": "purple", "zones": ["B1 西北閱覽區"],
                     "desc": "中文書庫北側靠牆的長桌"},
                    {"label": "B", "name": "中央閱覽區", "color": "blue", "zones": ["B1 中央閱覽區"],
                     "desc": "中文期刊合訂本旁、書庫之間的閱覽桌"},
                    {"label": "C", "name": "東北閱覽區", "color": "green", "zones": ["B1 東北閱覽區"],
                     "desc": "中文書庫東北側的閱覽桌"},
                    {"label": "D", "name": "德法俄文期刊室", "color": "red", "zones": ["B1 德法俄文期刊室"],
                     "desc": "德法俄文期刊合訂本室內的閱覽桌"},
                ],
            },
            {
                "id": "1F", "name": "1F", "image": "social-1f.png", "detector": "template",
                "desc": "入口樓層：期刊、新書、參考書與電腦檢索室",
                "dark_walls": True, "courtyard": False, "top": 0,
                "doors": [(1830, 565, 1840, 662)],        # 出入口
                "blank": [(0, 0, 2000, 52), (0, 80, 150, 500), (150, 340, 212, 500), (240, 85, 345, 145),
                          (1850, 585, 2000, 640), (220, 930, 450, 1175), (1135, 1080, 1420, 1137), (0, 1200, 2000, 1520)],
                "exclude": [
                    (1390, 690, 1560, 750),    # 流通櫃台（館員座位）
                    (755, 560, 965, 720),      # 沙發區：樣板比對不準，改用下面的位置
                    (1060, 325, 1102, 525),    # 讀報區：同上
                ],
                "extra_seats": [
                    (817, 585), (857, 585), (897, 585), (939, 622), (939, 661), (780, 641),   # 沙發區
                    (817, 697), (857, 697), (898, 697),
                    (1084, 346), (1084, 385), (1084, 464), (1084, 506),                       # 讀報區
                ],
                "zones": [
                    ("1F 西北閱覽區", (600, 100, 935, 285)),
                    ("1F 東北閱覽區", (1290, 100, 1600, 285)),
                    ("1F 中央閱覽區", (540, 320, 1110, 720)),
                    ("1F 西南閱覽區", (250, 500, 725, 935)),
                    ("1F 檢索室", (1340, 310, 1592, 552)),
                    ("1F 網路資源檢索室", (858, 798, 1112, 1165)),
                ],
                "labels": [
                    {"x": 1110, "y": 190, "text": "期刊區", "size": 30},
                    {"x": 1550, "y": 880, "text": "館員辦公室", "size": 30},
                    {"x": 1475, "y": 715, "text": "流通櫃台", "size": 22},
                    {"x": 1710, "y": 615, "text": "出入口", "size": 22},
                    {"x": 1030, "y": 425, "text": "讀報區", "size": 20, "vertical": True},
                ],
                "sections": [
                    {"label": "A", "name": "西北閱覽區", "color": "purple", "zones": ["1F 西北閱覽區"],
                     "desc": "主題書展旁的閱覽桌"},
                    {"label": "B", "name": "東北閱覽區", "color": "blue", "zones": ["1F 東北閱覽區"],
                     "desc": "日文、西文期刊之間的閱覽桌"},
                    {"label": "C", "name": "中央閱覽區", "color": "pink", "zones": ["1F 中央閱覽區"],
                     "desc": "西文新書旁的圓桌、沙發區與讀報區"},
                    {"label": "D", "name": "西南閱覽區", "color": "green", "zones": ["1F 西南閱覽區"],
                     "desc": "中文新書、中文參考書旁的閱覽桌"},
                    {"label": "E", "name": "檢索室", "color": "red", "zones": ["1F 檢索室"],
                     "desc": "檢索室內的電腦座位（需先劃位）"},
                    {"label": "F", "name": "網路資源檢索室", "color": "amber", "zones": ["1F 網路資源檢索室"],
                     "desc": "網路資源檢索室內的電腦座位"},
                ],
            },
            {
                "id": "2F", "name": "2F", "image": "social-2f.png", "detector": "template",
                "desc": "西文書庫樓層，東側有圓桌區與研討室",
                "dark_walls": True, "courtyard": False, "top": 0,
                "doors": [(1310, 693, 1400, 701)],        # 圓桌區下方的門
                "blank": [(500, 118, 755, 182), (90, 238, 160, 345), (240, 238, 308, 345),
                          (1715, 360, 1770, 475), (1140, 1035, 1230, 1080), (0, 1300, 2000, 1495)],
                "exclude": [
                    (1555, 300, 1705, 560),    # 研討室（另外借用，不算座位）
                    (980, 725, 1245, 885),     # 書架之間的空隙
                ],
                # 比對分數不夠的椅子（帶扶手的單人椅、長桌北側）：直接寫位置
                "extra_seats": [(438, 254), (600, 255), (565, 824), (597, 824), (629, 824), (661, 824)],
                "zones": [
                    ("2F 北側閱覽區", (330, 228, 1030, 420)),
                    ("2F 東北閱覽區", (1085, 222, 1560, 470)),
                    ("2F 圓桌區", (1240, 470, 1545, 692)),
                    ("2F 南側閱覽區", (540, 805, 820, 985)),
                ],
                "labels": [
                    {"x": 700, "y": 360, "text": "西文書庫", "size": 30},
                    {"x": 1360, "y": 110, "text": "西文書庫", "size": 30},
                    {"x": 380, "y": 900, "text": "西文書庫", "size": 30},
                    {"x": 1630, "y": 430, "text": "研討室", "size": 24},
                ],
                "sections": [
                    {"label": "A", "name": "北側閱覽區", "color": "purple", "zones": ["2F 北側閱覽區"],
                     "desc": "北側靠牆的單人座位"},
                    {"label": "B", "name": "東北閱覽區", "color": "blue", "zones": ["2F 東北閱覽區"],
                     "desc": "西文書庫東北側的閱覽桌"},
                    {"label": "C", "name": "圓桌區", "color": "pink", "zones": ["2F 圓桌區"],
                     "desc": "研討室旁的圓桌"},
                    {"label": "D", "name": "南側閱覽區", "color": "green", "zones": ["2F 南側閱覽區"],
                     "desc": "西文書庫南側的長桌"},
                ],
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

    做法：同一軸上與該列第一個座位相差 6px 以內的視為同一列／欄（對齊到同一條線；不連鎖，避免相隔較遠的座位被併到同一條線而重疊）；
    兩張座位在「原本分得比較開的那一軸」上，新距離至少 SEAT_SPACE，所以任兩個標記都不會重疊；
    其餘空白（相鄰列之間沒有座位衝突的部分）只保留一半、最多 90px。
    """
    coords = sorted({st[axis] for st in seats})
    clusters = []
    for v in coords:
        if clusters and v - clusters[-1][0] <= 6:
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


# ---------------------------------------------------------------- 中正圖書館（多樓層）
# 中正的平面圖與商院畫法不同：2F～4F 是「白色（或透明）桌子＋四周灰框小椅子」，B1 是「有顏色、標了編號的座位格」。
# 每層各自擷取座位，座標換成該樓層自己的座標（以建築外框左上角為原點），再依樓層 → 區域編號。

ZZ_BG = (243, 249, 221)      # 中正平面圖的地板底色
ZZ_TOP = 275                 # 標題列高度（以下才是平面圖）


def _load_rgb(path):
    import numpy as np
    from PIL import Image
    return np.asarray(Image.open(path).convert("RGB")).astype(int)


def _runs(profile, lo=0.4):
    out, start = [], None
    for i, v in enumerate(list(profile) + [0]):
        if v >= lo and start is None:
            start = i
        elif v < lo and start is not None:
            out.append((start, i))
            start = None
    return out


def detect_table_chairs(a, top=ZZ_TOP):
    """2F～4F：先找桌子（內部白色或地板色、四邊都有灰色框線的長方形），
    再看桌子每一邊外側 3～10px 的窄條：有椅子框線的連續區段就是椅子（一段太長代表好幾張相連的椅子）。
    回傳 (椅子中心點 [(x, y)], 桌子 [{x,y,w,h}])。斜放的桌子偵測不到，寫在 PLANS 的 extra_seats。"""
    import numpy as np
    from scipy import ndimage as ndi

    mx, mn = a.max(axis=2), a.min(axis=2)
    neutral = mx - mn <= 16
    line = neutral & (mn < 228)
    inner = ((mn >= 236) & (mx - mn <= 10)) | (np.abs(a - np.array(ZZ_BG)).max(axis=2) <= 8)
    feat = ~inner & (mx - mn <= 40)          # 椅子：不是白色也不是地板色的灰色像素
    inner &= ~line
    inner[:top] = False
    lab, _ = ndi.label(inner)
    tables = []
    for i, s in enumerate(ndi.find_objects(lab), 1):
        y0, y1, x0, x1 = s[0].start, s[0].stop, s[1].start, s[1].stop
        h, w = y1 - y0, x1 - x0
        if min(w, h) < 10 or w * h > 7000:
            continue
        area = (lab[s] == i).sum()
        if area < 100 or area / (w * h) < 0.88:
            continue
        sides = [line[max(0, y0 - 3):y0, x0:x1].any(axis=0).mean(), line[y1:y1 + 3, x0:x1].any(axis=0).mean(),
                 line[y0:y1, max(0, x0 - 3):x0].any(axis=1).mean(), line[y0:y1, x1:x1 + 3].any(axis=1).mean()]
        if min(sides) < 0.7:                  # 四邊都要有框線
            continue
        tables.append((x0, y0, x1, y1))

    chairs = []
    d0, d1 = 3, 10
    def hits_other_table(rect, me):
        # 窄條碰到別張桌子（例如上下兩張桌子只隔幾 px）：那是另一張桌子的框線，不是椅子
        return any(t != me and rect[0] < t[2] and t[0] < rect[2] and rect[1] < t[3] and t[1] < rect[3]
                   for t in tables)

    for me in tables:
        x0, y0, x1, y1 = me
        sides = [
            ((x0 - d1, y0, x0 - d0, y1), 1, y1 - y0, lambda c: (x0 - (d0 + d1) / 2, y0 + c)),
            ((x1 + d0, y0, x1 + d1, y1), 1, y1 - y0, lambda c: (x1 + (d0 + d1) / 2, y0 + c)),
            ((x0, y0 - d1, x1, y0 - d0), 0, x1 - x0, lambda c: (x0 + c, y0 - (d0 + d1) / 2)),
            ((x0, y1 + d0, x1, y1 + d1), 0, x1 - x0, lambda c: (x0 + c, y1 + (d0 + d1) / 2)),
        ]
        for rect, axis, side_len, pos in sides:
            strip = feat[max(0, rect[1]):rect[3], max(0, rect[0]):rect[2]]
            if strip.size == 0 or hits_other_table(rect, me):
                continue
            prof = strip.mean(axis=axis)
            for s0, s1 in _runs(prof):
                L = s1 - s0
                if L < 5 or L > 70:
                    continue
                if L >= 0.85 * side_len and prof[s0:s1].mean() >= 0.85:   # 實心長條是牆，不是椅子
                    continue
                k = max(1, round(L / 15)) if L > 22 else 1
                for j in range(k):
                    chairs.append(pos(s0 + (j + 0.5) * L / k))
    uniq = []
    for x, y in chairs:                       # 相鄰兩張桌子共用的椅子只算一次（椅子間距約 15px）
        if all(abs(x - u[0]) > 9 or abs(y - u[1]) > 9 for u in uniq):
            uniq.append((x, y))
    return uniq, [{"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0} for x0, y0, x1, y1 in tables]


def _ncc(D, t):
    """正規化交叉相關（FFT）：D 為整張圖（深色 = 大），t 為樣板。回傳與 D 同大小的相關係數。"""
    import numpy as np
    from scipy.signal import fftconvolve

    t = t - t.mean()
    n = t.size
    num = fftconvolve(D, t[::-1, ::-1], mode="same")
    ones = np.ones_like(t)
    s1 = fftconvolve(D, ones, mode="same")
    s2 = fftconvolve(D * D, ones, mode="same")
    var = np.maximum(s2 - s1 * s1 / n, 1e-6)
    return num / (np.sqrt(var) * np.sqrt((t * t).sum()))


def detect_chairs_template(a, templates, nms=11):
    """綜院：椅子的畫法都一樣（同一個圖示轉不同方向），用樣板比對找出來。
    templates = [{"image", "box", "thr", "scales", "dark"}]：從平面圖上截一張椅子當樣板，轉 8 個方向（每 45°）、
    數種大小，取相關係數超過 thr 的局部最大值。dark=True（電腦區深灰實心椅）旁邊有純黑（牆）的不算。
    圓桌另外找：白色圓形，東西南北各一張椅子。回傳 (椅子 [(x, y)], 桌子 [{x,y,w,h}])。"""
    import numpy as np
    from PIL import Image
    from scipy import ndimage as ndi

    gray = a.mean(axis=2)
    D = 255 - gray
    black = ndi.binary_dilation(gray < 40, iterations=4)
    colored = ndi.binary_dilation(a.max(axis=2) - a.min(axis=2) > 40, iterations=3)   # 椅子是灰白色，旁邊是彩色的是書架角
    score = np.full(D.shape, -1.0)
    for t in templates:
        src = Image.open(FLOORPLAN_DIR / t["image"]).convert("L")
        tpl0 = src.crop(t["box"])
        fill = int(np.median(np.asarray(tpl0)))
        for sc in t.get("scales", (1.0,)):
            base = tpl0.resize((round(tpl0.width * sc), round(tpl0.height * sc)), Image.BILINEAR)
            for ang in range(0, 360, 45):
                tt = base.rotate(ang, resample=Image.BILINEAR, expand=True, fillcolor=fill)
                r = _ncc(D, 255 - np.asarray(tt).astype(float)) - t["thr"]
                if t.get("dark"):
                    r[black] = -9
                r[colored] = -9
                np.maximum(score, r, out=score)
    pk = (score == ndi.maximum_filter(score, size=nms)) & (score >= 0)
    ys, xs = np.nonzero(pk)
    chairs = [(float(x), float(y)) for x, y in zip(xs, ys)]

    # 桌子：白色、四邊有框線的長方形；圓桌：白色圓形（填滿率約 π/4）
    white = (a.min(axis=2) >= 245)
    lab, _ = ndi.label(white)
    tables, rounds = [], []
    for i, sl in enumerate(ndi.find_objects(lab), 1):
        y0, y1, x0, x1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
        h, w = y1 - y0, x1 - x0
        if min(w, h) < 10 or w * h > 7000:
            continue
        fr = (lab[sl] == i).mean()
        if fr >= 0.88 and w * h >= 150:
            tables.append({"x": int(x0), "y": int(y0), "w": int(w), "h": int(h)})
        elif 0.72 <= fr <= 0.84 and abs(w - h) <= 4 and w >= 36:
            rounds.append(((x0 + x1) / 2, (y0 + y1) / 2, (w + h) / 4))
    for cx, cy, r in rounds:
        d = r + 7
        chairs += [(cx - d, cy), (cx + d, cy), (cx, cy - d), (cx, cy + d)]
        tables.append({"x": int(cx - r), "y": int(cy - r), "w": int(2 * r), "h": int(2 * r), "round": True})
    uniq = []
    for x, y in chairs:                       # 樣板與圓桌重複找到的同一張椅子只算一次
        if all(abs(x - u[0]) > 9 or abs(y - u[1]) > 9 for u in uniq):
            uniq.append((x, y))
    return uniq, tables


def detect_color_cells(a, colors, splits=(), top=ZZ_TOP):
    """B1：座位是有顏色的格子（格子裡有白色編號，格子之間是 1px 的灰色線）。
    先用閉運算把文字補起來，再扣掉灰色分隔線，每一塊就是一個座位；面積是一般格子好幾倍的（分隔線不明顯）依面積拆開。
    回傳 [(x, y)]、以及桌子（相連的格子合成一張）。"""
    import numpy as np
    from scipy import ndimage as ndi

    mx, mn = a.max(axis=2), a.min(axis=2)
    sep = (mx - mn <= 40) & (mx < 150)
    cells, table_mask = [], np.zeros(a.shape[:2], bool)
    for c in colors:
        m = np.abs(a - np.array(c)).max(axis=2) <= 34
        m[:top] = False
        m = ndi.binary_closing(m, structure=np.ones((7, 7)))
        table_mask |= m
        m &= ~sep
        m = ndi.binary_opening(m, iterations=1)
        lab, n = ndi.label(m)
        if not n:
            continue
        areas = ndi.sum(m, lab, range(1, n + 1))
        med = float(np.median([v for v in areas if v >= 120]))
        for i, (s, area) in enumerate(zip(ndi.find_objects(lab), areas), 1):
            if area < max(120, med * 0.5):     # 雜訊、植物
                continue
            comp = lab[s] == i
            ys, xs = np.nonzero(comp)
            xs = xs + s[1].start
            ys = ys + s[0].start
            # 主軸方向的延伸程度：一格約 1.5（直式長格約 2.3）；兩格黏在一起約 3（斜放的也一樣）
            P = np.stack([xs - xs.mean(), ys - ys.mean()])
            evals, evecs = np.linalg.eigh(np.cov(P))
            elong = (evals[1] / max(evals[0], 1e-6)) ** 0.5
            k = max(2, round(area / med)) if elong >= 2.6 else 1
            box = (s[1].start, s[0].start, s[1].stop, s[0].stop)
            k = next((n_ for r_, n_ in splits if inside(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), r_)), k)
            if k == 1:
                cells.append((xs.mean(), ys.mean()))
                continue
            # 好幾格黏在一起：沿主軸等分
            order = np.argsort(evecs[:, 1] @ P)
            for part in np.array_split(order, k):
                cells.append((xs[part].mean(), ys[part].mean()))
    lab, n = ndi.label(ndi.binary_dilation(table_mask, iterations=2))
    tables = []
    for i, s in enumerate(ndi.find_objects(lab), 1):
        y0, y1, x0, x1 = s[0].start, s[0].stop, s[1].start, s[1].stop
        # 斜放的桌子外接方形大多是空白，畫出來反而像一大塊障礙物，不畫
        if (x1 - x0) * (y1 - y0) >= 150 and (lab[s] == i).mean() >= 0.6:
            tables.append({"x": x0 + 2, "y": y0 + 2, "w": x1 - x0 - 4, "h": y1 - y0 - 4})
    return cells, tables


def detect_outline(a, top=262, dark=False, doors=(), voids=None):
    """建築外框：厚牆（灰色；dark=True 為黑色）圍起來的範圍，描成多邊形（輪廓追蹤 + Douglas-Peucker 簡化）。
    doors：牆上的缺口（門口），先畫成牆再找。voids 給一個 list 時，館內被牆圍起來的大塊空白（挖空、天井）
    也描成多邊形放進去。"""
    import numpy as np
    from scipy import ndimage as ndi

    H, W, _ = a.shape
    mx, mn = a.max(axis=2), a.min(axis=2)
    wall = (mx - mn <= 20) & (mx <= 60) if dark else (mx - mn <= 20) & (mn >= 80) & (mx <= 205)
    wall = ndi.binary_opening(wall, structure=np.ones((4, 4)))
    for x0, y0, x1, y1 in doors:
        wall[y0:y1, x0:x1] = True
    wall = ndi.binary_closing(wall, iterations=3)
    free = ~wall
    free[:top] = False
    lab, _ = ndi.label(free)
    border = set(np.unique(np.concatenate([lab[top, :], lab[-1, :], lab[top:, 0], lab[top:, -1]]))) - {0}
    inside_ = ~np.isin(lab, list(border))
    inside_[:top] = False
    if voids is not None:
        lab2, n2 = ndi.label(inside_ & free)
        sizes2 = ndi.sum(inside_ & free, lab2, range(1, n2 + 1))
        floor_id = int(np.argmax(sizes2)) + 1
        for i, sl in enumerate(ndi.find_objects(lab2), 1):
            comp = lab2[sl] == i
            if i == floor_id or comp.sum() < 8000 or (mn[sl][comp] >= 250).mean() < 0.9:
                continue
            m = np.zeros_like(inside_)
            m[sl] = comp
            m = ndi.binary_dilation(m, iterations=3)
            voids.append(trace_polygon(m, eps=4))
    inside_ = ndi.binary_fill_holes(inside_)
    lab, n = ndi.label(inside_)
    sizes = ndi.sum(inside_, lab, range(1, n + 1))
    inside_ = ndi.binary_opening(lab == (np.argmax(sizes) + 1), structure=np.ones((9, 9)))

    return trace_polygon(inside_, eps=4)


def trace_polygon(mask, eps=4):
    """描出遮罩（單一連通區塊）的外框：Moore-neighbour 輪廓追蹤 + Douglas-Peucker 簡化。"""
    import numpy as np

    H, W = mask.shape
    ys, xs = np.nonzero(mask)
    i = np.lexsort((xs, ys))[0]
    start = (int(xs[i]), int(ys[i]))
    dirs = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]
    pts, p, d = [start], start, 6
    for _ in range(400000):
        for k in range(8):
            nd = (d + 6 + k) % 8
            q = (p[0] + dirs[nd][0], p[1] + dirs[nd][1])
            if 0 <= q[0] < W and 0 <= q[1] < H and mask[q[1], q[0]]:
                p, d = q, nd
                break
        if p == start:
            break
        pts.append(p)
    if len(pts) < 4:
        return pts

    def rdp(seq):
        if len(seq) < 3:
            return seq
        p0, p1 = np.array(seq[0], float), np.array(seq[-1], float)
        v = p1 - p0
        L = np.hypot(*v) or 1
        P = np.array(seq, float)
        dist = np.abs(v[0] * (P[:, 1] - p0[1]) - v[1] * (P[:, 0] - p0[0])) / L
        j = int(np.argmax(dist))
        if dist[j] > eps:
            return rdp(seq[:j + 1])[:-1] + rdp(seq[j:])
        return [seq[0], seq[-1]]

    half = len(pts) // 2
    return rdp(pts[:half + 1])[:-1] + rdp(pts[half:] + [pts[0]])[:-1]


def detect_courtyard(a, top=ZZ_TOP):
    """中庭：綠色植物的範圍，回傳外接方形。"""
    import numpy as np
    from scipy import ndimage as ndi

    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    green = (g > r + 25) & (g > b + 25) & (g < 200)
    green[:top] = False
    green = ndi.binary_closing(green, iterations=6)
    lab, n = ndi.label(green)
    if not n:
        return None
    sizes = ndi.sum(green, lab, range(1, n + 1))
    # 中庭的樹叢可能分成好幾塊：取所有大塊（≥ 最大塊的 15%）的聯集範圍
    big = [s for s, v in zip(ndi.find_objects(lab), sizes) if v >= sizes.max() * 0.15]
    x0, y0 = min(s[1].start for s in big), min(s[0].start for s in big)
    x1, y1 = max(s[1].stop for s in big), max(s[0].stop for s in big)
    return {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}


def detect_shelves_any(a, seats, avoid=(), top=ZZ_TOP, plants=True):
    """書架：有顏色（非地板色、非灰色）的細長方塊。avoid 裡的範圍（中庭、座位格）不算。"""
    import numpy as np
    from scipy import ndimage as ndi

    mx, mn = a.max(axis=2), a.min(axis=2)
    colored = (mx - mn >= 18) & (np.abs(a - np.array(ZZ_BG)).max(axis=2) > 14)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    if plants:
        colored &= ~((g > r + 25) & (g > b + 25) & (g < 200))     # 植物
    colored[:top] = False
    colored = ndi.binary_closing(colored, iterations=1)
    lab, n = ndi.label(colored)
    out = []
    for i, s in enumerate(ndi.find_objects(lab), 1):
        y0, y1, x0, x1 = s[0].start, s[0].stop, s[1].start, s[1].stop
        w, h = x1 - x0, y1 - y0
        if min(w, h) < 6 or min(w, h) > 45 or max(w, h) / min(w, h) < 2.5:
            continue
        if (lab[s] == i).sum() < 150 or (lab[s] == i).mean() < 0.6:
            continue
        c = ((x0 + x1) / 2, (y0 + y1) / 2)
        if any(inside(c, (r_["x"], r_["y"], r_["x"] + r_["w"], r_["y"] + r_["h"])) for r_ in avoid):
            continue
        if any(x0 - 4 <= st[0] <= x1 + 4 and y0 - 4 <= st[1] <= y1 + 4 for st in seats):
            continue
        out.append({"x": int(x0), "y": int(y0), "w": int(w), "h": int(h), "kind": "shelf"})
    return out


def number_seats(seats, zones):
    """編號：區域順序 → 列（由上而下，y 相差 10px 內為同一列）→ 由左而右。seats 需有 zone、x、y。"""
    ROW_GAP = 10
    numbered = []
    for z in zones:
        group = sorted((s for s in seats if s["zone"] == z), key=lambda s: s["y"])
        rows, last_y = [], None
        for s in group:
            if last_y is None or s["y"] - last_y > ROW_GAP:
                rows.append([])
            rows[-1].append(s)
            last_y = s["y"]
        for row in rows:
            numbered += sorted(row, key=lambda s: s["x"])
    return numbered


def seat_boxes(seats):
    """每個區域範圍（zones 的一個長方形）內的座位各取外框（不含邊距），相交的合併。"""
    groups = {}
    for st in seats:
        groups.setdefault(st["rect"], []).append(st)
    # 先用座位本身的外框判斷是否相連（加邊距後才相交的不合併，union_outline 會把它們描成一個 L 形框）
    boxes = [[min(st["x"] for st in g), min(st["y"] for st in g),
              max(st["x"] for st in g), max(st["y"] for st in g)] for g in groups.values()]
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    return boxes


def auto_blocks(seats, pad=34):
    """分區沒有寫 blocks 時：依 seat_boxes 切塊（加邊距），維持原本的相對位置（to = 原座標平移），
    之後 relayout 會壓縮空白。像 B1 東北區「斜放的 BH 座位＋主要座位」會是兩塊。"""
    boxes = [[b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad] for b in seat_boxes(seats)]
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return [{"src": tuple(b), "to": (b[0] - x0 + 20, b[1] - y0 + 20)} for b in sorted(boxes, key=lambda b: (b[1], b[0]))]


DOT = 9      # 總覽圖座位圓點半徑（r=7）再留一點


def region_polygons(groups, width, height, pad=16, gap=16, link=34, fill=0.62, snap=40, cell=2, outline=None, blocked=(), wall=4, out_ok=0.08, out_max=1600, jog=6):
    """樓層總覽圖上各區的外框：由少數幾個大長方形拼成，只有大直角，互不重疊。
    groups = {區 id: [(x, y), ...]}。

    1. 每區相鄰（link 以內）的座位先併成小長方形（外擴 pad）。
    2. 反覆合併同一區的兩個長方形成為外接長方形：合併後的空白比例要夠小（填滿率 ≥ fill），
       而且外擴 gap 後不能碰到別區的長方形。每次挑多出空白最少的一對。
    3. 邊緣差不到 snap 的長方形把邊對齊（往外拉），消掉小台階；分開的幾塊用長方形帶子連起來。
    4. 聯集後描外框，只留轉角。
    回傳 {區 id: (多邊形 [[x, y], ...], 標籤位置 [x, y])}，標籤放在區內離邊界最遠的地方。"""
    import numpy as np
    from scipy import ndimage as ndi

    ids = list(groups)
    allpts = [(x, y, k) for k, sid in enumerate(ids) for x, y in groups[sid]]

    def area(r):
        return max(0, r[2] - r[0]) * max(0, r[3] - r[1])

    def hit(r, q, m=0):
        return r[0] < q[2] + m and q[0] < r[2] + m and r[1] < q[3] + m and q[1] < r[3] + m

    def bbox(r, q):
        return [min(r[0], q[0]), min(r[1], q[1]), max(r[2], q[2]), max(r[3], q[3])]

    def inter(r, q):
        return area([max(r[0], q[0]), max(r[1], q[1]), min(r[2], q[2]), min(r[3], q[3])])

    # 每個座位的方塊：離別區座位太近時縮小，至少蓋住圓點
    seat_rects = []
    for x, y, k in allpts:
        d = min((max(abs(x - x2), abs(y - y2)) for x2, y2, k2 in allpts if k2 != k), default=1e9)
        p_ = max(DOT, min(pad, (d - gap) / 2))
        seat_rects.append(([x - p_, y - p_, x + p_, y + p_], k))

    rects = []                       # [rect, 區 index]
    for k in range(len(ids)):        # 1. 相鄰座位先併成一組
        mine = [r for r, kk in seat_rects if kk == k]
        par = list(range(len(mine)))

        def find(i):
            while par[i] != i:
                par[i] = par[par[i]]
                i = par[i]
            return i
        for i in range(len(mine)):
            for j in range(i + 1, len(mine)):
                if hit(mine[i], mine[j], link - 2 * pad):
                    par[find(i)] = find(j)
        comp = {}
        for i in range(len(mine)):
            comp.setdefault(find(i), []).append(mine[i])
        for rs in comp.values():
            bb = rs[0]
            for r in rs[1:]:
                bb = bbox(bb, r)
            rects.append([bb, k, rs])

    # 建築外框內（往內縮 wall px）才能放長方形
    if outline:
        from PIL import Image as _I, ImageDraw as _D
        im = _I.new("1", (int(width) + 2, int(height) + 2), 0)
        _D.Draw(im).polygon([tuple(q) for q in outline], fill=1)
        ins = ndi.binary_dilation(np.asarray(im), iterations=wall)
        for r in blocked:                       # 大塊的房間、書架也不能蓋過去
            ins[max(int(r["y"]) + wall, 0):int(r["y"] + r["h"]) - wall, max(int(r["x"]) + wall, 0):int(r["x"] + r["w"]) - wall] = False
        integ = np.pad(ins.astype(np.int32).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    else:
        integ = None

    def outside(r):
        if integ is None:
            return False
        H_, W_ = integ.shape[0] - 1, integ.shape[1] - 1
        x0, y0 = max(int(np.floor(r[0])), 0), max(int(np.floor(r[1])), 0)
        x1, y1 = min(int(np.ceil(r[2])), W_), min(int(np.ceil(r[3])), H_)
        if x1 <= x0 or y1 <= y0:
            return False
        tot = integ[y1, x1] - integ[y0, x1] - integ[y1, x0] + integ[y0, x0]
        return (x1 - x0) * (y1 - y0) - tot > min(out_ok * (x1 - x0) * (y1 - y0), out_max)   # 超出外牆的部分不能太多

    def rdist(r, q):
        return max(q[0] - r[2], r[0] - q[2], q[1] - r[3], r[1] - q[3])

    def conflict(r, k, base=()):
        """r 會不會碰到別區：距離至少 gap；原本（base）就比 gap 近的，至少不能更近。"""
        if outside(r):
            return True
        for q, kk, _ in rects:
            if kk == k:
                continue
            need = min([gap] + [rdist(b, q) for b in base])
            if rdist(r, q) < max(need, 1):
                return True
        return False

    # 一組的外接長方形碰到別區 → 拆回單一座位
    out_rects = []
    for bb, k, rs in rects:
        if outside(bb) or any(kk != k and hit(bb, q, gap) for q, kk, _ in rects):
            out_rects += [[r, k, [r]] for r in rs]
        else:
            out_rects.append([bb, k, rs])
    rects = out_rects

    def union_area(rs):
        """幾個長方形聯集的面積（座標壓縮）。"""
        xs = sorted({v for r in rs for v in (r[0], r[2])})
        ys = sorted({v for r in rs for v in (r[1], r[3])})
        tot = 0
        for i in range(len(xs) - 1):
            for j in range(len(ys) - 1):
                cx, cy = (xs[i] + xs[i + 1]) / 2, (ys[j] + ys[j + 1]) / 2
                if any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in rs):
                    tot += (xs[i + 1] - xs[i]) * (ys[j + 1] - ys[j])
        return tot

    # 2. 反覆合併
    while True:
        cands = []
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                if rects[i][1] != rects[j][1]:
                    continue
                bb = bbox(rects[i][0], rects[j][0])
                u = union_area([rects[i][0], rects[j][0]])
                if u / area(bb) < fill - 0.15:
                    continue
                cands.append((area(bb) - u, i, j, bb))
        cands.sort(key=lambda c: c[0])
        done = False
        for cost, i, j, bb in cands:
            k = rects[i][1]
            while True:                 # 外接框碰到的同區長方形也一起吃進來
                members = [m for m, (r, kk, _) in enumerate(rects) if kk == k and hit(r, bb)]
                nb = bb
                for m in members:
                    nb = bbox(nb, rects[m][0])
                if nb == bb:
                    break
                bb = nb
            u = union_area([rects[m][0] for m in members])
            if u / area(bb) < fill:
                continue
            if conflict(bb, k, [rects[m][0] for m in members]):
                continue
            seats_ = [x for m in members for x in rects[m][2]]
            rects = [rr for m, rr in enumerate(rects) if m not in members] + [[bb, k, seats_]]
            done = True
            break
        if not done:
            break

    # 3a. 邊對齊：同一區兩個長方形相鄰（或重疊）、邊差不到 snap → 往外拉齊（連接帶加上去後再做一次）
    def align():
        changed = True
        while changed:
            changed = False
            for i in range(len(rects)):
                for j in range(len(rects)):
                    if i == j or rects[i][1] != rects[j][1]:
                        continue
                    A, B = rects[i][0], rects[j][0]
                    k = rects[i][1]
                    if not hit(A, B, 1):
                        continue
                    for e, better in ((0, min), (1, min), (2, max), (3, max)):
                        if A[e] != B[e] and abs(A[e] - B[e]) < snap:
                            v = better(A[e], B[e])
                            na, nb = list(A), list(B)
                            na[e] = nb[e] = v
                            if not conflict(na, k, [A]) and not conflict(nb, k, [B]):
                                rects[i][0], rects[j][0] = na, nb
                                A, B = na, nb
                                changed = True


    align()
    # 3b. 同一區分散的幾塊用帶子連起來
    def components(k):
        idx = [i for i, (r, kk, _) in enumerate(rects) if kk == k]
        par = {i: i for i in idx}

        def find(i):
            while par[i] != i:
                i = par[i]
            return i
        for a_ in idx:
            for b_ in idx:
                if a_ < b_ and hit(rects[a_][0], rects[b_][0], 1):
                    par[find(a_)] = find(b_)
        comp = {}
        for i in idx:
            comp.setdefault(find(i), []).append(i)
        return list(comp.values())

    def bridges(A, B, w):
        """A、B 之間的帶子（寬至少 w）：回傳 [([長方形...], 長度, 寬度)]。"""
        res = []
        for ax in (0, 1):                       # ax=0：上下相對（直的帶子）；ax=1：左右相對（橫的帶子）
            lo, hi = (0, 2) if ax == 0 else (1, 3)
            o0, o1 = max(A[lo], B[lo]), min(A[hi], B[hi])
            if o1 - o0 <= 0:
                continue
            c = (o0 + o1) / 2
            half = (o1 - o0) / 2 if w is None or o1 - o0 >= w else w / 2
            if w is None:                       # 整段重疊都接起來：兩塊直接併成 L／T 形
                half = (o1 - o0) / 2
            b0, b1 = c - half, c + half
            olo, ohi = (1, 3) if ax == 0 else (0, 2)
            s0, s1 = min(A[ohi], B[ohi]), max(A[olo], B[olo])
            if s1 <= s0:
                continue
            br = [b0, s0, b1, s1] if ax == 0 else [s0, b0, s1, b1]
            res.append(([br], s1 - s0, b1 - b0))
        if not res:                             # 斜對角：兩塊最近的角之間放一個方塊，或走 L 形
            ww = w or 2 * pad
            right, below = B[0] >= A[2], B[1] >= A[3]
            gx0, gx1 = (A[2], B[0]) if right else (B[2], A[0])
            gy0, gy1 = (A[3], B[1]) if below else (B[3], A[1])
            L = (gx1 - gx0) + (gy1 - gy0)
            res.append(([[gx0 - ww, gy0 - ww, gx1 + ww, gy1 + ww]], L, ww))
            # 先橫後直：A 靠 B 那一側的橫帶，接 B 靠 A 那一側的直帶
            hy = [A[3] - ww, A[3]] if below else [A[1], A[1] + ww]
            hx = [A[2] - ww, B[0] + ww] if right else [B[2] - ww, A[0] + ww]
            vx = [B[0], B[0] + ww] if right else [B[2] - ww, B[2]]
            vy = [hy[0], B[1] + ww] if below else [B[3] - ww, hy[1]]
            res.append(([[hx[0], hy[0], hx[1], hy[1]], [vx[0], vy[0], vx[1], vy[1]]], L, ww))
            # 先直後橫
            vx = [A[2] - ww, A[2]] if right else [A[0], A[0] + ww]
            vy = [A[3] - ww, B[1] + ww] if below else [B[3] - ww, A[1] + ww]
            hy = [B[1], B[1] + ww] if below else [B[3] - ww, B[3]]
            hx = [vx[0], B[0] + ww] if right else [B[2] - ww, vx[1]]
            res.append(([[vx[0], vy[0], vx[1], vy[1]], [hx[0], hy[0], hx[1], hy[1]]], L, ww))
        return res

    for k in range(len(ids)):
        for _ in range(20):
            comps = components(k)
            if len(comps) <= 1:
                break
            best = None
            for w in (None, 2 * pad, pad):      # 先試整段重疊都接起來，再試窄帶子
                for ca in range(len(comps)):
                    for cb in range(ca + 1, len(comps)):
                        for i in comps[ca]:
                            for j in comps[cb]:
                                A, B = rects[i][0], rects[j][0]
                                for brs, length_, width_ in bridges(A, B, w):
                                    if any(conflict(br, k, [A, B]) for br in brs):
                                        continue
                                    key = (length_, -width_)
                                    if best is None or key < best[0]:
                                        best = (key, brs)
                if best:
                    break
            if best is None:
                break
            rects += [[br, k, []] for br in best[1]]
    align()

    # 4. 聯集 → 描外框
    W, H = int(width) + 8, int(height) + 8
    gw, gh = W // cell + 2, H // cell + 2

    def to_mask(rs):
        m = np.zeros((gh, gw), bool)
        for r in rs:
            x0, y0 = int(np.floor(r[0] / cell)) + 1, int(np.floor(r[1] / cell)) + 1
            x1, y1 = int(np.ceil(r[2] / cell)) + 1, int(np.ceil(r[3] / cell)) + 1
            m[max(y0, 0):y1, max(x0, 0):x1] = True
        return m

    def trace_cells(m):
        ys, xs = np.nonzero(m)
        nxt = {}
        P = np.pad(m, 1)
        for y, x in zip(ys, xs):
            Y, X = y + 1, x + 1
            if not P[Y - 1, X]:
                nxt.setdefault((x, y), []).append((x + 1, y))
            if not P[Y, X + 1]:
                nxt.setdefault((x + 1, y), []).append((x + 1, y + 1))
            if not P[Y + 1, X]:
                nxt.setdefault((x + 1, y + 1), []).append((x, y + 1))
            if not P[Y, X - 1]:
                nxt.setdefault((x, y + 1), []).append((x, y))
        start = min(nxt, key=lambda q: (q[1], q[0]))
        pts, cur, prev_d = [start], start, (1, 0)
        while True:
            outs = nxt[cur]
            if len(outs) > 1:
                outs.sort(key=lambda q: -(prev_d[0] * (q[1] - cur[1]) - prev_d[1] * (q[0] - cur[0])))
            q = outs.pop(0)
            prev_d = (q[0] - cur[0], q[1] - cur[1])
            cur = q
            if cur == start:
                break
            pts.append(cur)
        res = []
        for k in range(len(pts)):
            a_, b_, c_ = pts[k - 1], pts[k], pts[(k + 1) % len(pts)]
            if (b_[0] - a_[0]) * (c_[1] - b_[1]) != (b_[1] - a_[1]) * (c_[0] - b_[0]):
                res.append(b_)
        return res

    def dejog(pts, lim):
        """拿掉很短的 Z 形錯位：p1→p2、p3→p4 同方向，中間 p2→p3 很短 → 把 p3→p4 那條邊移到 p1→p2 的線上。"""
        pts = [list(q) for q in pts]
        changed = True
        while changed and len(pts) > 4:
            changed = False
            n = len(pts)
            for k in range(n):
                p1, p2, p3, p4 = pts[k], pts[(k + 1) % n], pts[(k + 2) % n], pts[(k + 3) % n]
                if abs(p2[0] - p3[0]) + abs(p2[1] - p3[1]) > lim:
                    continue
                d1 = (np.sign(p2[0] - p1[0]), np.sign(p2[1] - p1[1]))
                d3 = (np.sign(p4[0] - p3[0]), np.sign(p4[1] - p3[1]))
                if d1 != d3:
                    continue
                ax = 1 if d1[1] == 0 else 0          # p1→p2 橫向 → 對齊 y
                p4[ax] = p1[ax]
                for q in sorted({(k + 1) % n, (k + 2) % n}, reverse=True):
                    pts.pop(q)
                changed = True
                break
        res = []                                     # 再去一次共線點
        for k in range(len(pts)):
            a_, b_, c_ = pts[k - 1], pts[k], pts[(k + 1) % len(pts)]
            if (b_[0] - a_[0]) * (c_[1] - b_[1]) != (b_[1] - a_[1]) * (c_[0] - b_[0]):
                res.append(b_)
        return res

    out = {}
    for k, sid in enumerate(ids):
        m = ndi.binary_fill_holes(to_mask([r for r, kk, _ in rects if kk == k]))
        lab, n = ndi.label(m)
        if n > 1:
            sys.exit(f"{sid} 區的長方形連不起來（{n} 塊），請調整區域劃分：{[[round(v) for v in r] for r, kk, _ in rects if kk == k]}")
        poly = dejog(trace_cells(m), jog / cell)
        inner = ndi.distance_transform_edt(m)
        ty, tx = np.unravel_index(np.argmax(inner), inner.shape)
        out[sid] = ([[int((x - 1) * cell), int((y - 1) * cell)] for x, y in poly],
                    [int((tx - 1) * cell + cell / 2), int((ty - 1) * cell + cell / 2)])
    # 檢查：只有水平垂直邊、多邊形互不重疊、每個座位都在自己區的框內
    from PIL import Image, ImageDraw
    masks = []
    for sid in ids:
        poly = out[sid][0]
        for k in range(len(poly)):
            a_, b_ = poly[k - 1], poly[k]
            if a_[0] != b_[0] and a_[1] != b_[1]:
                sys.exit(f"{sid} 區外框有斜邊")
        im = Image.new("1", (W + 40, H + 40), 0)
        ImageDraw.Draw(im).polygon([(x + 20, y + 20) for x, y in poly], fill=1)
        masks.append(np.asarray(im))
    over = (np.sum(masks, axis=0) > 1).sum()
    if over:
        sys.exit(f"總覽圖區域外框有 {over} px 重疊")
    for sid, m in zip(ids, masks):
        miss = [(x, y) for x, y in groups[sid] if not m[int(y) + 20, int(x) + 20]]
        if miss:
            sys.exit(f"{sid} 區有座位在外框外：{miss[:5]}")
    print("    外框轉角數：" + "、".join(f"{sid} {len(out[sid][0])}" for sid in ids))
    return out


def build_floors(code, preview=None):
    """多樓層的館（中正）：每層擷取座位與示意圖，分區後輸出一個 JSON。"""
    plan = PLANS[code]
    floors_out, all_seats, zone_order = [], [], []
    per_floor = []
    for fl in plan["floors"]:
        img = FLOORPLAN_DIR / fl["image"]
        if not img.exists():
            sys.exit(f"找不到 {img}")
        a = _load_rgb(img).copy()
        for x0, y0, x1, y1 in fl.get("blank", []):  # 圖例、標題：塗白再偵測
            a[y0:y1, x0:x1] = 255
        if fl["detector"] == "cells":
            pts, tables = detect_color_cells(a, fl["colors"], fl.get("splits", ()))
        elif fl["detector"] == "template":
            pts, tables = detect_chairs_template(a, plan["chair_templates"])
        else:
            pts, tables = detect_table_chairs(a)
        pts = [p for p in pts if not any(inside(p, e) for e in fl.get("exclude", []))]
        pts += [tuple(p) for p in fl.get("extra_seats", [])]
        tables += [dict(t) for t in fl.get("extra_tables", [])]
        voids = []
        outline = fl.get("outline") or detect_outline(a, top=fl.get("top", 262), dark=fl.get("dark_walls", False),
                                                      doors=fl.get("doors", ()), voids=voids)
        ox = min(p[0] for p in outline) - 16
        oy = min(p[1] for p in outline) - 16
        width = max(p[0] for p in outline) - ox + 16
        height = max(p[1] for p in outline) - oy + 16
        court = detect_courtyard(a) if fl.get("courtyard", True) else None
        shelves = detect_shelves_any(a, pts, avoid=([court] if court else []) + tables,
                                     top=fl.get("top", ZZ_TOP), plants=fl.get("courtyard", True))
        zones = fl["zones"]
        seats = []
        lost = [(round(x), round(y)) for x, y in pts if not any(inside((x, y), rect) for _z, rect in zones)]
        if lost:
            sys.exit(f"{fl['id']}：{len(lost)} 個座位不在任何區域內：{lost}")
        for x, y in pts:
            k = next((i for i, (_z, rect) in enumerate(zones) if inside((x, y), rect)), None)
            seats.append({"zone": zones[k][0], "floor": fl["id"], "x": round(x - ox), "y": round(y - oy),
                          "w": 12, "h": 12, "rect": k})

        def shift(r):
            return {**r, "x": int(r["x"] - ox), "y": int(r["y"] - oy)}

        sch = {
            "outline": [[int(x - ox), int(y - oy)] for x, y in outline],
            "areas": [{**shift(court), "kind": "garden"}] if court else [],
            "rooms": [shift(r) for r in fl.get("rooms", [])],
            # 館內挖空（天井）：最後才畫，蓋掉合併後書架範圍超出的部分
            "voids": [[[int(x - ox), int(y - oy)] for x, y in v] for v in voids],
            "shelves": merge_shelves([shift(r) for r in shelves], seats),
            "tables": [shift(t) for t in tables],
            "labels": [{**lb, "x": lb["x"] - ox, "y": lb["y"] - oy} for lb in fl.get("labels", [])],
        }
        per_floor.append((fl, seats, sch, (ox, oy), width, height, a))
        for sec in fl["sections"]:              # 編號依分區順序（A 區先編）
            for z in sec["zones"]:
                if z not in zone_order:
                    zone_order.append(z)
        all_seats += seats

    all_seats = number_seats(all_seats, zone_order)
    for i, s in enumerate(all_seats, 1):
        s["no"] = str(i)

    sections_out = []
    for fl, seats, sch, (ox, oy), width, height, _a in per_floor:
        secs = []
        for sec in fl["sections"]:
            blocks = [{"src": tuple(b["src"]), "to": tuple(b["to"])} for b in sec.get("blocks", [])] or auto_blocks(
                [s for s in seats if s["zone"] in sec["zones"]])
            secs.append({**sec, "id": f"{fl['id']}-{sec['label']}", "blocks": blocks,
                         "labels": sec.get("labels", [])})
        built = build_sections({"sections": secs}, seats, sch)
        polys = region_polygons({sec["id"]: [(s["x"], s["y"]) for s in seats if s["zone"] in sec["zones"]] for sec in secs},
                                width, height, outline=sch["outline"],
                                blocked=[r for r in sch["rooms"] + sch["shelves"] if r["w"] * r["h"] >= 12000]
                                + [{"x": min(x for x, _ in v), "y": min(y for _, y in v),
                                    "w": max(x for x, _ in v) - min(x for x, _ in v),
                                    "h": max(y for _, y in v) - min(y for _, y in v)} for v in sch.get("voids", [])])
        for b, sec in zip(built, secs):
            poly, tag = polys[sec["id"]]
            xs, ys = [q[0] for q in poly], [q[1] for q in poly]
            b.update({"floor": fl["id"], "label": sec["label"], "outlines": [poly], "tag": tag,
                      "regions": [[min(xs), min(ys), max(xs), max(ys)]]})
        sections_out += built
        floors_out.append({"id": fl["id"], "name": fl["name"], "desc": fl.get("desc", ""),
                           "width": width, "height": height, "schematic": sch})

    out = {
        "library": code, "title": plan["title"],
        "zones": [z for z in zone_order if any(s["zone"] == z for s in all_seats)],
        "seats": [{k: s[k] for k in ("no", "zone", "floor", "x", "y", "w", "h")} for s in all_seats],
        "floors": floors_out,
        "sections": sections_out,
    }
    dest = FLOORPLAN_DIR / f"{code}.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{dest.relative_to(ROOT)}：{len(all_seats)} 個座位")
    for f in floors_out:
        print(f"  {f['id']}：{sum(1 for s in all_seats if s['floor'] == f['id'])} 個座位，總覽 {f['width']}x{f['height']}")
    for sec in sections_out:
        print(f"    {sec['id']} {sec['name']}：{len(sec['seats'])} 個座位，{sec['width']}x{sec['height']}")

    if preview:
        from PIL import Image, ImageDraw
        for fl, seats, sch, (ox, oy), width, height, a in per_floor:
            im = Image.fromarray(a.astype("uint8"))
            d = ImageDraw.Draw(im)
            for s in seats:
                x, y = s["x"] + ox, s["y"] + oy
                d.rectangle((x - 7, y - 7, x + 7, y + 7), outline=(255, 0, 255), width=2)
                d.text((x - 6, y - 5), s["no"], fill=(0, 0, 0))
            for z, rect in fl["zones"]:
                d.rectangle(rect, outline=(0, 120, 255), width=3)
                d.text((rect[0] + 6, rect[1] + 6), z, fill=(0, 80, 200))
            p = Path(preview)
            dest_p = p.with_name(f"{p.stem}-{fl['id']}{p.suffix}")
            im.save(dest_p)
            print("預覽：", dest_p)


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
    if "floors" in PLANS[args.code]:
        build_floors(args.code, args.preview)
    else:
        build(args.code, args.preview)
