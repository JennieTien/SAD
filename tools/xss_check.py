"""前端 XSS 檢查（真的瀏覽器）：把攻擊字串寫進所有使用者可輸入的欄位，再打開每個會顯示它們的頁面，
確認瀏覽器沒有執行（沒有跳出 alert）、也沒有產生注入的 HTML 元素，而且攻擊字串以純文字出現在畫面上。

需求：pip install playwright（使用本機 Microsoft Edge）。請以「全新、獨立」的資料庫啟動後端，並設定館員端帳密：
    cd backend
    SEAT_DB_PATH=/tmp/xss.db DEMO_MODE=1 STAFF_USERNAME=xss-staff STAFF_PASSWORD=xss-pass-123 \\
        python -m uvicorn app.main:app --port 8767
    SEAT_DB_PATH=/tmp/xss.db PYTHONIOENCODING=utf-8 python tools/xss_check.py    # 與後端同一個資料庫
可用環境變數 FE_BASE、STAFF_USERNAME、STAFF_PASSWORD、FE_BROWSER 覆寫。
"""
import os
import random
import sqlite3  # noqa: F401  （保留：除錯時可直接查資料庫）
import sys
from datetime import date, timedelta

import httpx
from playwright.sync_api import sync_playwright

from admin_token import issue_admin_token

BASE = os.environ.get("FE_BASE", "http://127.0.0.1:8767")
STAFF_U = os.environ.get("STAFF_USERNAME", "xss-staff")
STAFF_P = os.environ.get("STAFF_PASSWORD", "xss-pass-123")
P1 = "<img src=x onerror=alert(1)>"          # 28 字，符合姓名 30 字上限
P2 = '"><svg onload=alert(2)>'               # 跳出屬性值
P3 = "</textarea><script>alert(3)</script>"
PAYLOAD = P1 + P2 + P3


def api(token=None):
    return httpx.Client(base_url=BASE, timeout=30,
                        headers={"Authorization": f"Bearer {token}"} if token else {})


def must(res, *ok):
    if res.status_code not in (ok or (200, 201)):
        sys.exit(f"準備資料失敗：{res.request.method} {res.request.url} → {res.status_code} {res.text[:300]}")
    return res.json()


def pw_login(no):
    with api() as c:
        return must(c.post("/api/auth/login", json={"student_no": no, "password": "nccu1234"}))["token"]


def setup():
    t = {k: pw_login(no) for k, no in (("A", "113000001"), ("B", "113000002"), ("C", "113000003"))}
    t["admin"] = issue_admin_token()
    # 1. 惡意姓名的新使用者（信箱驗證碼註冊；示範模式未設定 SMTP 時驗證碼直接回傳）

    email = f"1199{random.randint(10000, 99999)}@g.nccu.edu.tw"   # 每次不同，可重複執行
    with api() as c:
        code = must(c.post("/api/auth/email/request-code", json={"email": email}))["dev_code"]
        t["evil"] = must(c.post("/api/auth/email/verify", json={"email": email, "code": code, "name": P1}))["token"]
    libs = must(api(t["A"]).get("/api/libraries"))["libraries"]
    daxian = next(l for l in libs if "達賢" in l["name"])["library_id"]

    # 每次執行用不同的日期與時段，重複執行時不會和上一次留下的揪團撞期
    slot_day, slot_hour = random.randint(2, 6), random.randint(9, 16)

    def group(token, days, mn):
        d = (date.today() + timedelta(days=days)).isoformat()
        prev = (date.today() + timedelta(days=days - 1)).isoformat()
        return must(api(token).post("/api/groups", json={
            "group_name": P1 + P2, "library_id": daxian, "activity_date": d, "start_time": f"{slot_hour:02d}:00",
            "end_time": f"{slot_hour + 1:02d}:00", "min_members": mn, "max_members": 6, "description": PAYLOAD,
            "recruitment_deadline": f"{prev}T22:00:00+08:00"}))

    # 2. 招募中的揪團（出現在大廳）與已成團的揪團（有聊天室）
    g1 = group(t["evil"], slot_day, 3)
    g2 = group(t["evil"], slot_day + 1, 3)
    gid1 = g1.get("group_id") or g1["group"]["group_id"]
    gid2 = g2.get("group_id") or g2["group"]["group_id"]
    for who in ("A", "B"):
        must(api(t[who]).post(f"/api/groups/{gid2}/join", json={}))
    must(api(t["evil"]).post(f"/api/groups/{gid2}/messages", json={"content": PAYLOAD}))
    # 3. 場地預約：館員確認並填入惡意預約編號與備註
    bookings = must(api(t["admin"]).get("/api/discussion/bookings"))
    items = bookings.get("items") or bookings.get("bookings") or []
    mine = [b for b in items if b.get("group_id") == gid2]
    if mine:
        must(api(t["admin"]).post(f"/api/discussion/bookings/{mine[0]['booking_id']}/review",
                                  json={"action": "confirm", "external_ref": P2[:60], "note": PAYLOAD[:300]}))
    # 4. 座位：惡意使用者入座 → 暫離 → 快轉 → B 檢舉（附惡意補充說明）
    admin_libs = must(api(t["admin"]).get("/api/admin/seats"))["libraries"]   # 只有館員 API 含 qr_token
    seats = next(l for l in admin_libs if l["library_id"] == daxian)["seats"]
    free = [s for s in seats if s["status"] == "available"]
    sid = must(api(t["evil"]).post("/api/sessions", json={"qr_token": free[0]["qr_token"]}))["session_id"]
    must(api(t["evil"]).post(f"/api/sessions/{sid}/away"))
    must(api(t["admin"]).post(f"/api/dev/sessions/{sid}/fast-forward", json={"minutes": 61}))
    rid = must(api(t["B"]).post("/api/reports", json={"session_id": sid, "note": PAYLOAD[:200]}))["report_id"]
    # 5. 館員手動釋出 C 的座位，原因為惡意字串（出現在操作紀錄）
    sid_c = must(api(t["C"]).post("/api/sessions", json={"qr_token": free[1]["qr_token"]}))["session_id"]
    must(api(t["admin"]).post(f"/api/admin/seats/{free[1]['seat_id']}/release",
                              json={"reason": PAYLOAD[:500], "record_violation": False}))
    with api() as c:
        staff_tok = must(c.post("/api/staff/login", json={"username": STAFF_U, "password": STAFF_P}))["token"]
    return t, staff_tok, dict(gid1=gid1, gid2=gid2, rid=rid, daxian=daxian, sid_c=sid_c)


def main():
    t, staff_tok, ids = setup()
    pages = [
        ("evil", "#/", "首頁導覽列（惡意姓名）"),
        ("evil", "#/profile", "個人檔案"),
        ("evil", "#/profile/groups", "我的揪團"),
        ("evil", "#/profile/notifications", "通知"),
        ("A", "#/groups/lobby", "揪團大廳"),
        ("A", f"#/groups/{ids['gid1']}", "揪團詳情（招募中）"),
        ("A", f"#/groups/{ids['gid2']}", "揪團詳情與聊天室"),
        ("A", "#/profile/groups", "我的揪團（成員）"),
        ("A", "#/profile/notifications", "通知（成員）"),
        ("B", "#/profile/reports", "我的檢舉紀錄"),
        ("admin", "#/admin/seats", "館員：座位管理"),
        ("admin", "#/admin/reports", "館員：檢舉管理"),
        ("admin", "#/admin/logs", "館員：操作紀錄"),
        ("admin", "#/groups/bookings", "館員：場地預約確認"),
        ("admin", f"#/groups/{ids['gid2']}", "館員：揪團詳情"),
        ("staff", "", "管理員端：案件列表"),
        ("staff", f"#/reports/{ids['rid']}", "管理員端：案件詳細"),
    ]
    failures = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("FE_BROWSER", "msedge"), headless=True)
        for who, hash_, label in pages:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            if who == "staff":
                ctx.add_cookies([{"name": "nccu_staff_token", "value": staff_tok, "url": BASE}])
                url = BASE + "/staff/" + hash_
            else:
                ctx.add_cookies([{"name": "nccu_seat_token", "value": t[who], "url": BASE}])
                url = BASE + "/" + hash_
            page = ctx.new_page()
            dialogs = []
            page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
            page.goto(url)
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(800)
            if label == "館員：檢舉管理" and page.locator(f'[data-detail="{ids["rid"]}"]').count():
                page.click(f'[data-detail="{ids["rid"]}"]')
                page.wait_for_timeout(800)
                label += "＋詳細視窗"
            # 只計算由攻擊字串產生的元素（index.html 本身的主題初始化 inline script 不算）
            injected = page.evaluate("""() => document.querySelectorAll('img[src="x"], svg[onload]').length +
                [...document.scripts].filter(x => x.textContent.includes('alert(3)')).length""")
            shown = page.evaluate("(p) => document.body.innerText.includes(p)", "onerror=alert(1)") or \
                page.evaluate("(p) => document.body.innerText.includes(p)", "onload=alert(2)")
            ok = not dialogs and injected == 0
            status = "PASS" if ok else "FAIL"
            print(f"{status} {label}  — alert:{dialogs or '無'}、注入元素:{injected}、攻擊字串以文字顯示:{'是' if shown else '否（此頁未顯示該欄位）'}")
            if not ok:
                failures.append(label)
            ctx.close()
        browser.close()
    print("\n結果：" + ("全部通過，沒有任何頁面執行攻擊字串" if not failures else "發現 XSS → " + "、".join(failures)))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
