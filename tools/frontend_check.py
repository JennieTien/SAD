"""前端自動走查（成員 B）：用真的瀏覽器點過學生端新功能，並以 axe-core 檢查無障礙。

axe-core 就是 Lighthouse「Accessibility」分數使用的檢查引擎，這裡要求 serious／critical 等級違規為 0。

需求：本機已安裝 Microsoft Edge（Windows 內建）。不需要 Node.js。
    python -m venv .venv-fe
    .venv-fe/Scripts/pip install playwright        # macOS/Linux：.venv-fe/bin/pip
    # 另開一個終端機，以獨立資料庫啟動後端（不影響 backend/data/seats.db）：
    cd backend && SEAT_DB_PATH=/tmp/fe-check.db python -m uvicorn app.main:app --port 8765
    # 執行（Windows 請加 PYTHONIOENCODING=utf-8 以免中文亂碼）：
    SEAT_DB_PATH=/tmp/fe-check.db .venv-fe/Scripts/python tools/frontend_check.py    # 與後端同一個資料庫
截圖輸出到 tools/shots/（已加入 .gitignore）。axe-core 由 CDN 載入，需要網路。
可用環境變數 FE_BASE 指定網址、FE_BROWSER=chrome 改用 Chrome。
"""
import json
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from admin_token import issue_admin_token

BASE = os.environ.get("FE_BASE", "http://127.0.0.1:8765")
OUT = Path(__file__).resolve().parent / "shots"
OUT.mkdir(exist_ok=True)
AXE = "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js"

results = []
def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  — {detail}" if detail else ""), flush=True)

def axe(page, label):
    page.add_script_tag(url=AXE)
    r = page.evaluate("""async () => {
      const r = await axe.run(document, { runOnly: { type: 'tag', values: ['wcag2a','wcag2aa','best-practice'] } });
      return r.violations.map(v => ({ id: v.id, impact: v.impact, n: v.nodes.length,
        sample: v.nodes.slice(0,3).map(n => n.target.join(' ') + ' :: ' + (n.failureSummary||'').split('\\n').slice(0,2).join(' ')) }));
    }""")
    serious = [v for v in r if v["impact"] in ("serious", "critical")]
    check(f"axe {label}: 無 serious/critical 違規", not serious, json.dumps(r, ensure_ascii=False)[:1500] if r else "")
    return r

def login(page, no):
    page.goto(BASE + "/#/login")
    page.wait_for_selector(f'.demo-account[data-no="{no}"]')
    page.click(f'.demo-account[data-no="{no}"]')
    page.wait_for_function("location.hash !== '#/login'")
    page.wait_for_selector(".page-head, .profile-head, .tabs, .card")

with sync_playwright() as p:
    browser = p.chromium.launch(channel=os.environ.get("FE_BROWSER", "msedge"), headless=True)
    errors = []

    # ---------------- 館員：取得一張真的 QR Code 圖片（之後拿來測拍照辨識）
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    ctx.add_cookies([{"name": "nccu_seat_token", "value": issue_admin_token(), "url": BASE}])
    page.goto(BASE + "/#/admin/seats")
    page.wait_for_selector("[data-qr]")
    token = page.get_attribute("[data-qr]", "data-qr")
    page.click("[data-qr]")
    page.wait_for_selector(".qr-img svg", timeout=15000)
    page.locator(".qr-img").screenshot(path=str(OUT / "qr.png"))
    check("館員 QR 圖片產生", (OUT / "qr.png").stat().st_size > 1000, token)
    ctx.close()

    # ---------------- 學生（手機尺寸）
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    login(page, "113000001")

    # 首頁推薦空位
    page.wait_for_selector(".recommend")
    libs = page.evaluate("fetch('/api/libraries').then(r=>r.json())")["libraries"]
    cand = [l for l in libs if l["available"] > 0]
    exp = sorted(enumerate(cand), key=lambda x: (-x[1]["available"] / x[1]["total_seats"], -x[1]["available"], x[0]))[0][1]
    txt = page.inner_text(".recommend")
    check("推薦空位與實際空位一致", exp["name"] in txt and f"{exp['available']} / {exp['total_seats']}" in txt, txt.replace("\n", " "))
    no_h_scroll = page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    check("首頁 390px 無水平捲動", no_h_scroll)
    page.screenshot(path=str(OUT / "m-dashboard.png"), full_page=True)
    axe(page, "首頁")

    page.click(".recommend a.btn")
    page.wait_for_selector(".seat-grid, .section-card")
    check("一鍵前往推薦的館並只看空位", f"/libraries/{exp['library_id']}" in page.url and "filter=available" in page.url, page.url)
    # 以下測座位頁的篩選、搜尋與座位視窗：用座位最少的法學院 A 區（五館都是平面圖）
    dx = next(l for l in libs if l["name"] == "法學院圖書館")
    page.goto(BASE + f"/#/libraries/{dx['library_id']}?section=2F-A&filter=available")
    page.wait_for_selector(".plan .pseat")
    check("只看空位：篩選按鈕為按下狀態", page.get_attribute('[data-filter="available"]', "aria-pressed") == "true", page.url)
    dims = page.evaluate("[...document.querySelectorAll('.pseat')].every(s => s.classList.contains('st-available') !== s.classList.contains('dim'))")
    check("只看空位：非空位全部淡化", dims)

    # 座位搜尋
    page.fill("#seatSearch", "９９９")
    page.press("#seatSearch", "Enter")
    msg = page.inner_text("#seatSearchMsg")
    check("搜尋不存在編號有提示", "沒有" in msg and not page.query_selector(".modal-backdrop"), msg)
    page.fill("#seatSearch", "０１２號")
    page.press("#seatSearch", "Enter")
    page.wait_for_selector(".modal-backdrop.show")
    title = page.inner_text(".modal-title")
    check("搜尋「０１２號」開啟 12 號座位", " 12 號座位" in title, title)
    page.screenshot(path=str(OUT / "m-search-modal.png"))
    axe(page, "座位視窗")
    # 焦點鎖定
    for _ in range(8):
        page.keyboard.press("Tab")
    inside = page.evaluate("!!document.activeElement.closest('.modal')")
    check("Modal 內 Tab 不會跑出視窗", inside)
    page.keyboard.press("Escape")
    page.wait_for_function("!document.querySelector('.modal-backdrop')")
    back = page.evaluate("document.activeElement?.dataset?.seat || document.activeElement?.id")
    check("關閉視窗後焦點回到座位", bool(back), str(back))
    page.click('[data-filter="all"]')
    page.screenshot(path=str(OUT / "m-library.png"), full_page=True)
    check("座位頁 390px 無水平捲動", page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    axe(page, "座位頁")

    # 深色模式
    page.click("#themeBtn")
    t1 = page.evaluate("document.documentElement.dataset.theme")
    page.reload()
    page.wait_for_selector(".plan .pseat")
    t2 = page.evaluate("document.documentElement.dataset.theme")
    stored = page.evaluate("localStorage.getItem('theme')")
    check("深色模式切換並於重新整理後保留", t1 == "dark" and t2 == "dark" and stored == "dark", f"{t1}/{t2}/{stored}")
    page.screenshot(path=str(OUT / "m-library-dark.png"), full_page=True)
    axe(page, "座位頁（深色）")
    page.click("#themeBtn")

    # 掃描頁：拍照辨識（Edge Windows 沒有 BarcodeDetector → 走 jsQR，與 iPhone 相同路徑）
    page.goto(BASE + "/#/scan")
    page.wait_for_selector("#photoInput", state="attached")
    has_bd = page.evaluate("'BarcodeDetector' in window")
    has_cam_btn = page.query_selector("#camBtn") is not None
    check("掃描頁顯示相機按鈕（localhost 為安全來源）", has_cam_btn)
    page.screenshot(path=str(OUT / "m-scan.png"), full_page=True)
    axe(page, "掃描頁")
    page.set_input_files("#photoInput", str(OUT / "qr.png"))
    try:
        page.wait_for_function(f"location.hash === '#/seat/qr/{token}'", timeout=10000)
        ok = True
    except Exception:
        ok = False
    check(f"拍照辨識 QR → 導向入座確認（解碼器：{'BarcodeDetector' if has_bd else 'jsQR'}）", ok,
          page.url + " | " + (page.inner_text("#scanStatus") if page.query_selector("#scanStatus") else ""))
    page.wait_for_selector(".qr-card, .card.narrow")
    page.screenshot(path=str(OUT / "m-qr-confirm.png"), full_page=True)

    # 手動輸入：完整網址（別的主機也接受）與錯誤內容
    page.goto(BASE + "/#/scan")
    page.wait_for_selector("#manualForm", state="attached")
    page.click(".manual summary")
    page.fill("#manualForm input", "hello world!")
    page.click("#manualForm button")
    check("手動輸入非座位內容有提示", "不是本系統" in page.inner_text("#scanStatus"))
    page.fill("#manualForm input", f"https://example.edu/#/seat/qr/{token}")
    page.click("#manualForm button")
    page.wait_for_function(f"location.hash === '#/seat/qr/{token}'")
    check("手動輸入網址 → 導向入座確認", True)

    # 無效 token 頁有「重新掃描」
    page.goto(BASE + "/#/seat/qr/zz000000000000")
    page.wait_for_selector("text=QR Code 無效")
    check("無效 QR 顯示重新掃描", page.query_selector('a[href="#/scan"].btn') is not None)

    # 錯誤碼備用中文訊息（模擬後端回傳非 JSON 的 500）
    page.route("**/api/me/history", lambda r: r.fulfill(status=500, body="Internal Server Error", content_type="text/plain"))
    page.goto(BASE + "/#/profile/history")
    page.wait_for_selector(".error-card")
    check("500 非 JSON 回應顯示中文訊息", "伺服器發生錯誤" in page.inner_text(".error-card"), page.inner_text(".error-card"))
    page.unroute("**/api/me/history")

    page.goto(BASE + "/#/profile")
    page.wait_for_selector(".profile-head")
    axe(page, "個人檔案")

    # 使用者選單鍵盤操作
    page.focus("#userMenuBtn")
    page.keyboard.press("ArrowDown")
    first = page.evaluate("document.activeElement.textContent.trim()")
    page.keyboard.press("ArrowDown")
    second = page.evaluate("document.activeElement.textContent.trim()")
    page.keyboard.press("Escape")
    closed = page.evaluate("document.getElementById('userMenu').hidden && document.activeElement.id === 'userMenuBtn'")
    check("使用者選單可用方向鍵與 Esc 操作", first == "我的個人檔案" and second == "我的座位" and closed, f"{first} → {second}")

    # PWA
    man = page.evaluate("fetch('/manifest.json').then(r=>r.json())")
    icons_ok = all(page.evaluate(f"fetch('{i['src']}').then(r=>r.ok)") for i in man["icons"])
    check("manifest 與圖示可讀取", icons_ok and man["display"] == "standalone")

    # 登入頁
    ctx2 = browser.new_context(viewport={"width": 390, "height": 844})
    p2 = ctx2.new_page()
    p2.goto(BASE + "/#/login")
    p2.wait_for_selector("#emailForm")
    axe(p2, "登入頁")
    p2.screenshot(path=str(OUT / "m-login.png"), full_page=True)

    # 桌機版截圖
    ctx3 = browser.new_context(viewport={"width": 1366, "height": 900})
    p3 = ctx3.new_page()
    p3.on("pageerror", lambda e: errors.append(str(e)))
    login(p3, "113000002")
    p3.wait_for_selector(".recommend")
    p3.screenshot(path=str(OUT / "d-dashboard.png"), full_page=True)
    p3.goto(BASE + f"/#/libraries/{dx['library_id']}")
    p3.wait_for_selector(".section-card")
    p3.screenshot(path=str(OUT / "d-library.png"), full_page=True)

    # ---------------- 商學院平面圖座位圖：先選區域，再看該區平面圖
    commerce = next(l for l in libs if l["name"] == "商學院圖書館")
    plan = p3.evaluate("fetch('/floorplans/commerce.json').then(r=>r.json())")
    secs = plan["sections"]
    p3.goto(BASE + f"/#/libraries/{commerce['library_id']}")
    p3.wait_for_selector(".section-card")
    check("商學院先顯示選擇區域（卡片與總覽圖各 4 區）",
          p3.locator(".section-card").count() == len(secs) == 4 and p3.locator(".ov-region").count() == 4)
    check("分區座位數合計＝平面圖座位數＝總座位數",
          sum(len(x["seats"]) for x in secs) == len(plan["seats"]) == commerce["total_seats"],
          f"{[len(x['seats']) for x in secs]} / {commerce['total_seats']}")
    card_av = p3.evaluate("[...document.querySelectorAll('.section-card b.num')].reduce((a, b) => a + Number(b.textContent), 0)")
    check("各區空位數合計＝館內空位", card_av == commerce["available"], f"{card_av}/{commerce['available']}")
    p3.screenshot(path=str(OUT / "d-sections.png"), full_page=True)
    axe(p3, "選擇區域（桌機）")

    # 逐區檢查：標記數、對準分區圖座標、狀態數
    worst, total_counts = 0, [0, 0, 0, 0]
    for i, sec in enumerate(secs):
        if i == 0:
            p3.click(f'.section-card[data-section="{sec["id"]}"]')
        else:
            p3.click(f'.section-tab[data-section="{sec["id"]}"]')
        p3.wait_for_selector(".plan .pseat")
        p3.wait_for_timeout(200)
        n = p3.evaluate("document.querySelectorAll('.plan .pseat').length")
        check(f"{sec['id']} 區平面圖標記數正確（網址帶 section）",
              n == len(sec["seats"]) and f"section={sec['id']}" in p3.evaluate("location.hash"), f"{n}/{len(sec['seats'])}")
        worst = max(worst, p3.evaluate("""(sec) => {
          const box = document.querySelector('#planScroll .plan').getBoundingClientRect();
          const k = sec.width / box.width;
          const pos = Object.fromEntries(sec.seats.map(s => [s.no, s]));
          let worst = 0;
          for (const b of document.querySelectorAll('.plan .pseat')) {
            const r = b.getBoundingClientRect();
            const no = b.textContent.trim();
            const cx = (r.left + r.width / 2 - box.left) * k, cy = (r.top + r.height / 2 - box.top) * k;
            worst = Math.max(worst, Math.abs(cx - pos[no].x), Math.abs(cy - pos[no].y));
          }
          return worst;
        }""", sec))
        c = p3.evaluate("['available','occupied','away','reportable'].map(s => document.querySelectorAll('.plan .pseat.st-' + s).length)")
        total_counts = [x + y for x, y in zip(total_counts, c)]
    check("座位標記對準分區圖上的椅子", worst <= 1.5, f"最大偏差 {worst:.2f}px")
    check("四區狀態數合計與統計一致", total_counts == [commerce["available"], commerce["occupied"], commerce["away"] - commerce["away_overdue"], commerce["away_overdue"]], str(total_counts))
    p3.screenshot(path=str(OUT / "d-plan.png"), full_page=True)
    axe(p3, "分區平面圖（桌機）")

    # 回到所有區域、瀏覽器上一頁回到分區
    p3.click('.section-nav [data-section=""]')
    p3.wait_for_selector(".section-card")
    p3.go_back()
    p3.wait_for_selector(".plan .pseat")
    check("「上一頁」回到剛才的分區", f"section={secs[-1]['id']}" in p3.evaluate("location.hash"), p3.evaluate("location.hash"))

    # 點選座位 → 開啟詳細視窗
    first_av = p3.get_attribute(".plan .pseat.st-available", "data-seat")
    p3.click(f'.plan .pseat[data-seat="{first_av}"]')
    p3.wait_for_selector(".modal-backdrop.show")
    check("點選平面圖座位開啟詳細視窗且可入座", p3.query_selector('.modal [data-act="sit"]') is not None, p3.inner_text(".modal-title"))
    p3.keyboard.press("Escape")
    p3.wait_for_function("!document.querySelector('.modal-backdrop')")

    # 縮放
    cur_sec = next(x for x in secs if f"section={x['id']}" in p3.evaluate("location.hash"))
    p3.click('[data-zoom="out"]')
    z0 = p3.inner_text("#zoomLabel")
    p3.click('[data-zoom="in"]')
    z1 = p3.inner_text("#zoomLabel")
    w = p3.evaluate("document.querySelector('#planScroll .plan').getBoundingClientRect().width")
    check("放大按鈕改變平面圖大小", z0 != z1 and abs(w - cur_sec["width"] * int(z1.rstrip('%')) / 100) < 2, f"{z0} → {z1}, {w:.0f}px")

    # 搜尋別區的座位 → 自動切到該區並開啟
    target_no = next(x for x in secs if x["id"] != cur_sec["id"])["seats"][0]["no"]
    target_sec = next(x["id"] for x in secs if any(st["no"] == target_no for st in x["seats"]))
    p3.fill("#seatSearch", target_no)
    p3.press("#seatSearch", "Enter")
    p3.wait_for_selector(".modal-backdrop.show")
    check(f"搜尋別區的 {target_no} 號：切到 {target_sec} 區並開啟視窗",
          f" {target_no} 號座位" in p3.inner_text(".modal-title") and f"section={target_sec}" in p3.evaluate("location.hash"),
          p3.evaluate("location.hash"))
    p3.keyboard.press("Escape")

    # 重畫後保留捲動位置（先等前一步搜尋的平滑捲動結束；用最大的 B 區確保可以捲動）
    p3.goto(BASE + f"/#/libraries/{commerce['library_id']}?section=B")
    p3.wait_for_selector(".plan .pseat")
    p3.click('[data-zoom="in"]')
    p3.click('[data-zoom="in"]')
    p3.wait_for_timeout(1500)
    sc_before = p3.evaluate("(() => { const s = document.getElementById('planScroll'); s.scrollTop = 200; s.scrollLeft = 300; return [s.scrollLeft, s.scrollTop]; })()")
    p3.evaluate("window.dispatchEvent(new CustomEvent('app:refresh'))")
    p3.wait_for_timeout(1200)
    sc_after = p3.evaluate("(() => { const s = document.getElementById('planScroll'); return [s.scrollLeft, s.scrollTop]; })()")
    check("即時更新重畫後保留平面圖位置", sc_before == sc_after, f"{sc_before} → {sc_after}")

    # 只有平面圖，沒有「列表」切換；四區預設縮放比例相同（標記在畫面上一樣大）
    check("商學院只有平面圖（沒有列表切換）", p3.query_selector('[data-view]') is None)
    zooms = []
    for sec in secs:
        p3.goto(BASE + f"/#/libraries/{commerce['library_id']}?section={sec['id']}")
        p3.wait_for_selector(".plan .pseat")
        zooms.append(p3.inner_text("#zoomLabel"))
    check("四區預設縮放相同", len(set(zooms)) == 1, str(zooms))
    sizes = p3.evaluate("[...new Set([...document.querySelectorAll('.plan .pseat')].map(b => Math.round(b.getBoundingClientRect().width)))]")
    check("同一區所有座位標記一樣大", len(sizes) == 1, str(sizes))

    # 資料庫與平面圖不一致（例如沒有重建 seed）→ 改用方格並提示
    def fake_plan(route):
        bad = dict(plan, seats=plan["seats"][:30])
        route.fulfill(status=200, content_type="application/json", body=json.dumps(bad))
    ctx4 = browser.new_context(viewport={"width": 1366, "height": 900})
    p4 = ctx4.new_page()
    p4.route("**/floorplans/commerce.json", fake_plan)
    login(p4, "113000003")
    p4.goto(BASE + f"/#/libraries/{commerce['library_id']}")
    p4.wait_for_selector(".seat-grid")
    check("平面圖與資料不符時改用方格並提示重建", "seed --reset" in p4.inner_text(".seatmap-card"))

    # 手機
    page.goto(BASE + f"/#/libraries/{commerce['library_id']}")
    page.wait_for_selector(".section-card")
    check("手機選擇區域頁面本身無水平捲動", page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    axe(page, "選擇區域（手機）")
    page.tap('.section-card[data-section="C"]')
    page.wait_for_selector(".plan .pseat")
    m_zoom = page.inner_text("#zoomLabel")
    check("手機預設放大到可點選（100%）", m_zoom == "100%", m_zoom)
    check("手機平面圖頁面本身無水平捲動", page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    page.screenshot(path=str(OUT / "m-plan.png"), full_page=False)
    axe(page, "平面圖（手機）")
    page.tap(".plan .pseat.st-occupied")
    page.wait_for_selector(".modal-backdrop.show")
    check("手機點選平面圖座位", "號座位" in page.inner_text(".modal-title"))
    page.screenshot(path=str(OUT / "m-plan-modal.png"))

    # ---------------- 中正：多樓層（2F～4F），先選樓層與區域，再看該區平面圖
    zz = next(l for l in libs if l["name"] == "中正圖書館")
    zplan = p3.evaluate("fetch('/floorplans/zhongzheng.json').then(r=>r.json())")
    zsecs, zfloors = zplan["sections"], zplan["floors"]
    check("中正分區座位數合計＝平面圖座位數＝總座位數",
          sum(len(x["seats"]) for x in zsecs) == len(zplan["seats"]) == zz["total_seats"],
          f"{len(zplan['seats'])} / {zz['total_seats']}")
    p3.keyboard.press("Escape")
    p3.goto(BASE + f"/#/libraries/{zz['library_id']}")
    p3.wait_for_selector(".floor-tab")
    check("中正顯示 3 個樓層，預設 2F",
          [b.inner_text().split("\n")[0] for b in p3.query_selector_all(".floor-tab")] == ["2F", "3F", "4F"]
          and p3.get_attribute('.floor-tab[data-floor="2F"]', "aria-pressed") == "true")
    floor_av = 0
    for f in zfloors:
        p3.click(f'.floor-tab[data-floor="{f["id"]}"]')
        p3.wait_for_function(f"document.querySelector('.floor-tab[data-floor=\"{f['id']}\"]').getAttribute('aria-pressed') === 'true'")
        mine = [x for x in zsecs if x["floor"] == f["id"]]
        cards = p3.evaluate("[...document.querySelectorAll('.section-card')].map(c => c.dataset.section)")
        regions = p3.locator(".ov-region").count()
        dots = p3.locator(".ov-seat").count()
        av = p3.evaluate("[...document.querySelectorAll('.section-card b.num')].reduce((a, b) => a + Number(b.textContent), 0)")
        floor_av += av
        check(f"中正 {f['id']}：卡片、總覽區域與座位點都只顯示本層（網址帶 floor）",
              cards == [x["id"] for x in mine] and regions == len(mine) and dots == sum(len(x["seats"]) for x in mine)
              and f"floor={f['id']}" in p3.evaluate("location.hash"), f"{cards} / {regions} / {dots}")
    check("中正各層空位合計＝館內空位", floor_av == zz["available"], f"{floor_av}/{zz['available']}")
    p3.click('.floor-tab[data-floor="2F"]')
    p3.screenshot(path=str(OUT / "d-zz-floor.png"), full_page=True)
    axe(p3, "中正選擇樓層與區域（桌機）")

    # 逐區：標記數、只列同樓層的區域分頁、狀態合計；所有區預設縮放相同且顯示編號
    zcounts, zzooms = [0, 0, 0, 0], set()
    for sec in zsecs:
        p3.goto("about:blank")   # 只改 hash 時舊畫面還在，會數到上一區的座位
        p3.goto(BASE + f"/#/libraries/{zz['library_id']}?section={sec['id']}")
        p3.wait_for_selector(".plan .pseat")
        n = p3.locator(".plan .pseat").count()
        tabs = p3.evaluate("[...document.querySelectorAll('.section-tab')].map(t => t.dataset.section)")
        same_floor = [x["id"] for x in zsecs if x["floor"] == sec["floor"]]
        if n != len(sec["seats"]) or tabs != same_floor:
            check(f"中正 {sec['id']} 區標記數與區域分頁", False, f"{n}/{len(sec['seats'])} {tabs}")
        c = p3.evaluate("['available','occupied','away','reportable'].map(s => document.querySelectorAll('.plan .pseat.st-' + s).length)")
        zcounts = [x + y for x, y in zip(zcounts, c)]
        zzooms.add(p3.inner_text("#zoomLabel"))
    check(f"中正 {len(zsecs)} 區狀態數合計與統計一致",
          zcounts == [zz["available"], zz["occupied"], zz["away"] - zz["away_overdue"], zz["away_overdue"]], str(zcounts))
    check("中正所有區預設縮放相同且 ≥ 95%（顯示編號）",
          len(zzooms) == 1 and int(next(iter(zzooms)).rstrip("%")) >= 95, str(zzooms))
    p3.goto(BASE + f"/#/libraries/{zz['library_id']}?section=3F-B")
    p3.wait_for_selector(".plan .pseat")
    p3.screenshot(path=str(OUT / "d-zz-plan.png"), full_page=True)
    axe(p3, "中正分區平面圖（桌機）")
    p3.click('.section-nav [data-section=""]')
    p3.wait_for_selector(".section-card")
    check("中正從分區回到選擇區域時停在同一層",
          p3.get_attribute('.floor-tab[data-floor="3F"]', "aria-pressed") == "true" and "floor=3F" in p3.evaluate("location.hash"),
          p3.evaluate("location.hash"))
    # 驗收 T1 用的 5 號座位：在 3F 搜尋，自動切到 2F 的分區
    sec5 = next(x for x in zsecs if any(st["no"] == "5" for st in x["seats"]))
    p3.fill("#seatSearch", "5")
    p3.press("#seatSearch", "Enter")
    p3.wait_for_selector(".modal-backdrop.show")
    msg = p3.inner_text("#seatSearchMsg")
    check(f"中正搜尋 5 號：切到 {sec5['id']} 並開啟視窗",
          f"section={sec5['id']}" in p3.evaluate("location.hash") and " 5 號座位" in p3.inner_text(".modal-title")
          and f"{sec5['floor']} {sec5['label']} 區" in msg, msg)
    p3.keyboard.press("Escape")

    page.goto(BASE + f"/#/libraries/{zz['library_id']}")
    page.wait_for_selector(".floor-tab")
    check("手機中正選擇樓層頁面無水平捲動", page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    page.screenshot(path=str(OUT / "m-zz-floor.png"), full_page=True)
    axe(page, "中正選擇樓層（手機）")

    # ---------------- 綜院（B1、1F、2F）、達賢（2F～7F）：多樓層，同中正的流程
    def check_multifloor(lib_name, short, code, floor_ids, shot_floor, shot_sec, tag):
        so = next(l for l in libs if l["name"] == lib_name)
        splan = p3.evaluate(f"fetch('/floorplans/{code}.json').then(r=>r.json())")
        ssecs, sfloors = splan["sections"], splan["floors"]
        check(f"{short}分區座位數合計＝平面圖座位數＝總座位數",
              sum(len(x["seats"]) for x in ssecs) == len(splan["seats"]) == so["total_seats"],
              f"{len(splan['seats'])} / {so['total_seats']}")
        p3.goto(BASE + f"/#/libraries/{so['library_id']}")
        p3.wait_for_selector(".floor-tab")
        check(f"{short}顯示 {len(floor_ids)} 個樓層（{'、'.join(floor_ids)}），預設 {floor_ids[0]}",
              [b.inner_text().split("\n")[0] for b in p3.query_selector_all(".floor-tab")] == floor_ids
              and p3.get_attribute(f'.floor-tab[data-floor="{floor_ids[0]}"]', "aria-pressed") == "true")
        floor_av, ok_floors = 0, []
        for f in sfloors:
            p3.click(f'.floor-tab[data-floor="{f["id"]}"]')
            p3.wait_for_function(f"document.querySelector('.floor-tab[data-floor=\"{f['id']}\"]').getAttribute('aria-pressed') === 'true'")
            mine = [x for x in ssecs if x["floor"] == f["id"]]
            cards = p3.evaluate("[...document.querySelectorAll('.section-card')].map(c => c.dataset.section)")
            ok_floors.append(cards == [x["id"] for x in mine] and p3.locator(".ov-region").count() == len(mine)
                             and p3.locator(".ov-seat").count() == sum(len(x["seats"]) for x in mine))
            floor_av += p3.evaluate("[...document.querySelectorAll('.section-card b.num')].reduce((a, b) => a + Number(b.textContent), 0)")
        check(f"{short}各層：卡片、總覽區域與座位點都只顯示本層", all(ok_floors), str(ok_floors))
        check(f"{short}各層空位合計＝館內空位", floor_av == so["available"], f"{floor_av}/{so['available']}")
        # 總覽圖的分區外框：互不重疊（逐層用格點檢查），轉角不多（可以是斜邊）
        def poly_mask(poly, w, h, step=4):
            inside = set()
            for gy in range(0, h, step):
                y = gy + step / 2
                xs = sorted(x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                            for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]) if (y0 <= y) != (y1 <= y))
                for a_, b_ in zip(xs[::2], xs[1::2]):
                    inside.update((gx, gy) for gx in range(int(a_ // step) * step, int(b_) + 1, step) if a_ <= gx + step / 2 <= b_)
            return inside
        most, overlap = 0, 0
        for f in sfloors:
            seen = set()
            for x in (x for x in ssecs if x["floor"] == f["id"]):
                poly = x["outlines"][0]
                most = max(most, len(poly))
                m = poly_mask(poly, f["width"], f["height"])
                overlap += len(seen & m)
                seen |= m
        check(f"{short}總覽圖分區外框互不重疊、轉角不多（≤ 12）", most <= 12 and overlap == 0, f"最多 {most} 個轉角，重疊 {overlap}")
        p3.click(f'.floor-tab[data-floor="{shot_floor}"]')
        p3.screenshot(path=str(OUT / f"d-{tag}-floor.png"), full_page=True)
        axe(p3, f"{short}選擇樓層與區域（桌機）")
        scounts, szooms, bad = [0, 0, 0, 0], set(), []
        for sec in ssecs:
            p3.goto("about:blank")
            p3.goto(BASE + f"/#/libraries/{so['library_id']}?section={sec['id']}")
            p3.wait_for_selector(".plan .pseat")
            n = p3.locator(".plan .pseat").count()
            tabs = p3.evaluate("[...document.querySelectorAll('.section-tab')].map(t => t.dataset.section)")
            if n != len(sec["seats"]) or tabs != [x["id"] for x in ssecs if x["floor"] == sec["floor"]]:
                bad.append(f"{sec['id']} {n}/{len(sec['seats'])} {tabs}")
            c = p3.evaluate("['available','occupied','away','reportable'].map(s => document.querySelectorAll('.plan .pseat.st-' + s).length)")
            scounts = [x + y for x, y in zip(scounts, c)]
            szooms.add(p3.inner_text("#zoomLabel"))
        check(f"{short} {len(ssecs)} 區標記數與區域分頁正確", not bad, "; ".join(bad))
        check(f"{short} {len(ssecs)} 區狀態數合計與統計一致",
              scounts == [so["available"], so["occupied"], so["away"] - so["away_overdue"], so["away_overdue"]], str(scounts))
        check(f"{short}所有區預設縮放相同且 ≥ 95%（顯示編號）",
              len(szooms) == 1 and int(next(iter(szooms)).rstrip("%")) >= 95, str(szooms))
        p3.goto(BASE + f"/#/libraries/{so['library_id']}?section={shot_sec}")
        p3.wait_for_selector(".plan .pseat")
        p3.screenshot(path=str(OUT / f"d-{tag}-plan.png"), full_page=True)
        axe(p3, f"{short}分區平面圖（桌機）")

    check_multifloor("綜院圖書館", "綜院", "social", ["B1", "1F", "2F"], "1F", "1F-C", "so")
    check_multifloor("達賢圖書館", "達賢", "daxian", ["2F", "3F", "4F", "5F", "7F"], "3F", "3F-A", "dx")

    # 法學院只有一層：不顯示樓層分頁，直接選區域
    p3.goto(BASE + f"/#/libraries/{dx['library_id']}")
    p3.wait_for_selector(".section-card")
    check("法學院只有一層：不顯示樓層分頁，直接顯示 2 區",
          p3.locator(".floor-tab").count() == 0 and p3.locator(".section-card").count() == 2)
    p3.screenshot(path=str(OUT / "d-law-floor.png"), full_page=True)

    check("沒有 JavaScript 錯誤", not errors, "; ".join(errors)[:1000])
    browser.close()

fails = [r for r in results if not r[1]]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
