"""效能、併發與 SSE 即時更新測試（獨立腳本，不放進 pytest 的預設執行）。

會直接在 --db 指定的「測試用」資料庫建立壓測帳號與登入權杖，請勿指向正式的 backend/data/seats.db。

步驟：
    # 1. 以獨立資料庫啟動後端（另開一個終端機）
    cd backend
    SEAT_DB_PATH=/tmp/load.db DEMO_MODE=1 python -m uvicorn app.main:app --port 8766
    # 2. 執行（Windows 請加 PYTHONIOENCODING=utf-8）
    python tools/load_test.py --db /tmp/load.db --base http://127.0.0.1:8766 --users 100 --sse 100

測試內容：
    1. 基準延遲：單一使用者讀取座位圖。
    2. 搶同一個座位：N 人同時掃同一個 QR Code，必須恰好 1 人成功、其餘 409 SEAT_TAKEN。
    3. 完整流程併發：N 人同時「看館別 → 看座位 → 入座 → 暫離 → 回座 → 離座」，記錄每個 API 的平均與 p95。
    4. SSE：開 M 條 /api/events 連線，做一次寫入，量測所有連線收到 change 事件的時間；並比較有／無 SSE 連線時的 API 延遲。
    5. 結束後檢查資料庫不變條件：沒有一人兩席、沒有一位兩人。
"""
import argparse
import hashlib
import secrets
import sqlite3
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx

PREFIX = "LT"           # 壓測帳號學號前綴


def iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def provision(db_path, n):
    """建立 n 個壓測學生帳號並直接寫入登入權杖（與 tests/test_groups.py 的 who fixture 相同做法）。"""
    conn = sqlite3.connect(db_path, timeout=30)
    now = datetime.now(timezone.utc)
    headers = []
    for i in range(n):
        no = f"{PREFIX}{i:05d}"
        conn.execute("INSERT OR IGNORE INTO users(student_no, name, role, created_at) VALUES (?, ?, 'student', ?)",
                     (no, f"壓測{i}", iso(now)))
        uid = conn.execute("SELECT user_id FROM users WHERE student_no = ?", (no,)).fetchone()[0]
        tok = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO auth_token(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                     (hashlib.sha256(tok.encode()).hexdigest(), uid, iso(now), iso(now + timedelta(hours=6))))
        headers.append({"Authorization": f"Bearer {tok}"})
    # 結束壓測帳號尚未結束的座位紀錄，讓腳本可以重複執行
    conn.execute("UPDATE seat_session SET status = 'ended', ended_at = ?, end_reason = 'leave' "
                 "WHERE status <> 'ended' AND user_id IN (SELECT user_id FROM users WHERE student_no LIKE ?)",
                 (iso(now), PREFIX + "%"))
    conn.commit()
    free = [r[0] for r in conn.execute(
        "SELECT s.qr_token FROM seat s WHERE s.is_active = 1 AND NOT EXISTS (SELECT 1 FROM seat_session ss "
        "WHERE ss.seat_id = s.seat_id AND ss.status <> 'ended') ORDER BY s.seat_id").fetchall()]
    conn.close()
    return headers, free


def check_hash_format(base):
    """確認後端的權杖雜湊方式與這支腳本一致（sha256 hex），否則壓測帳號登不進去。"""
    sys.path.insert(0, "backend")
    try:
        from app.security import hash_token
        assert hash_token("x") == hashlib.sha256(b"x").hexdigest(), "hash_token 格式與腳本不同"
    except ImportError:
        pass


def pct(values, p):
    if not values:
        return float("nan")
    s = sorted(values)
    return s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))]


class Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = {}

    def add(self, name, ms, status):
        with self.lock:
            self.data.setdefault(name, []).append((ms, status))

    def report(self, title):
        print(f"\n== {title}")
        print(f"{'API':<28}{'次數':>6}{'平均ms':>10}{'p95ms':>10}{'最大ms':>10}{'錯誤':>6}")
        for name, rows in self.data.items():
            ms = [r[0] for r in rows]
            errs = sum(1 for r in rows if r[1] >= 500 or r[1] == 0)
            print(f"{name:<28}{len(rows):>6}{statistics.mean(ms):>10.1f}{pct(ms, 95):>10.1f}{max(ms):>10.1f}{errs:>6}")


def call(client, rec, name, method, url, **kw):
    t = time.perf_counter()
    try:
        r = client.request(method, url, **kw)
        status = r.status_code
    except httpx.HTTPError:
        r, status = None, 0
    rec.add(name, (time.perf_counter() - t) * 1000, status)
    return r


def baseline(base, h, rounds=30):
    rec = Recorder()
    with httpx.Client(base_url=base, timeout=30) as c:
        lib = c.get("/api/libraries", headers=h).json()["libraries"][0]["library_id"]
        for _ in range(rounds):
            call(c, rec, "GET seats", "GET", f"/api/libraries/{lib}/seats", headers=h)
    return rec


def race_one_seat(base, headers, token):
    barrier = threading.Barrier(len(headers))
    results = []

    def go(h):
        with httpx.Client(base_url=base, timeout=60) as c:
            barrier.wait()
            r = c.post("/api/sessions", json={"qr_token": token}, headers=h)
            code = r.json().get("error", {}).get("code") if r.status_code != 201 else "OK"
            results.append((r.status_code, code, h, r.json().get("session_id") if r.status_code == 201 else None))

    with ThreadPoolExecutor(len(headers)) as ex:
        list(ex.map(go, headers))
    # 全部搶完才離座，避免座位被釋出後又被後到的請求坐走
    with httpx.Client(base_url=base, timeout=60) as c:
        for _, _, h, sid in results:
            if sid:
                c.post(f"/api/sessions/{sid}/leave", headers=h)
    return [(s, code) for s, code, _, _ in results]


def full_flow(base, headers, tokens):
    rec = Recorder()
    barrier = threading.Barrier(len(headers))

    def go(args):
        h, tok = args
        with httpx.Client(base_url=base, timeout=60) as c:
            barrier.wait()
            libs = call(c, rec, "GET libraries", "GET", "/api/libraries", headers=h)
            lib = libs.json()["libraries"][0]["library_id"] if libs is not None and libs.status_code == 200 else 1
            call(c, rec, "GET seats", "GET", f"/api/libraries/{lib}/seats", headers=h)
            r = call(c, rec, "POST sit", "POST", "/api/sessions", json={"qr_token": tok}, headers=h)
            if r is None or r.status_code != 201:
                return
            sid = r.json()["session_id"]
            call(c, rec, "POST away", "POST", f"/api/sessions/{sid}/away", headers=h)
            call(c, rec, "GET me", "GET", "/api/me", headers=h)
            call(c, rec, "POST return", "POST", f"/api/sessions/{sid}/return", headers=h)
            call(c, rec, "POST leave", "POST", f"/api/sessions/{sid}/leave", headers=h)

    t = time.perf_counter()
    with ThreadPoolExecutor(len(headers)) as ex:
        list(ex.map(go, zip(headers, tokens)))
    return rec, time.perf_counter() - t


def sse_test(base, headers, writer_h, token, n_conn, wait=15):
    """開 n_conn 條 SSE，等全部連上後做一次入座，量測每條連線收到 change 的延遲。"""
    connected = threading.Barrier(n_conn + 1, timeout=60)
    got = [None] * n_conn
    stop = threading.Event()
    write_at = [None]
    initial = [None] * n_conn

    def listen(i, h):
        try:
            with httpx.Client(base_url=base, timeout=httpx.Timeout(5, read=wait + 10)) as c:
                with c.stream("GET", "/api/events", headers=h) as r:
                    if r.status_code != 200:
                        got[i] = f"HTTP {r.status_code}"
                        connected.wait()
                        return
                    waited = False
                    for line in r.iter_lines():
                        if line.startswith("data:"):
                            if initial[i] is None:
                                initial[i] = line
                                if not waited:
                                    waited = True
                                    connected.wait()
                                continue
                            if write_at[0] is not None:
                                got[i] = (time.perf_counter() - write_at[0]) * 1000
                                return
                        if stop.is_set():
                            return
        except Exception as e:      # noqa: BLE001
            got[i] = f"ERR {type(e).__name__}"
            try:
                connected.wait()
            except threading.BrokenBarrierError:
                pass

    threads = [threading.Thread(target=listen, args=(i, headers[i % len(headers)]), daemon=True)
               for i in range(n_conn)]
    for t in threads:
        t.start()
    connected.wait()
    time.sleep(1.5)
    # SSE 連線開著時的 API 延遲
    rec = baseline(base, writer_h, rounds=30)
    with httpx.Client(base_url=base, timeout=30) as c:
        write_at[0] = time.perf_counter()
        r = c.post("/api/sessions", json={"qr_token": token}, headers=writer_h)
        sid = r.json().get("session_id")
    for t in threads:
        t.join(wait)
    stop.set()
    if sid:
        with httpx.Client(base_url=base, timeout=30) as c:
            c.post(f"/api/sessions/{sid}/leave", headers=writer_h)
    return got, rec


def herd(base, headers, writer_h, token, rounds=3):
    """尖峰情境：一次寫入（有人入座）之後，所有開著座位圖的人同時重新抓座位圖與個人資料
    （等同前端收到 SSE change 後的行為，且不加任何隨機延遲，是最壞情況）。"""
    rec = Recorder()
    with httpx.Client(base_url=base, timeout=60) as c:
        lib = c.get("/api/libraries", headers=writer_h).json()["libraries"][0]["library_id"]
    for _ in range(rounds):
        with httpx.Client(base_url=base, timeout=60) as c:
            sid = c.post("/api/sessions", json={"qr_token": token}, headers=writer_h).json().get("session_id")
        barrier = threading.Barrier(len(headers))
        spans = []

        def go(h):
            with httpx.Client(base_url=base, timeout=60) as c:     # 建立連線用戶端不計時
                barrier.wait()
                t0 = time.perf_counter()
                call(c, rec, "GET me", "GET", "/api/me", headers=h)
                call(c, rec, "GET seats（尖峰）", "GET", f"/api/libraries/{lib}/seats", headers=h)
                spans.append((t0, time.perf_counter()))

        with ThreadPoolExecutor(len(headers)) as ex:
            list(ex.map(go, headers))
        # 從大家同時出發到最後一個人拿到座位圖
        rec.add("一輪全部完成", (max(e for _, e in spans) - min(s for s, _ in spans)) * 1000, 200)
        if sid:
            with httpx.Client(base_url=base, timeout=60) as c:
                c.post(f"/api/sessions/{sid}/leave", headers=writer_h)
    return rec


def invariants(db_path):
    conn = sqlite3.connect(db_path, timeout=30)
    two_seats = conn.execute("SELECT COUNT(*) FROM (SELECT user_id FROM seat_session WHERE status <> 'ended' "
                             "GROUP BY user_id HAVING COUNT(*) > 1)").fetchone()[0]
    two_people = conn.execute("SELECT COUNT(*) FROM (SELECT seat_id FROM seat_session WHERE status <> 'ended' "
                              "GROUP BY seat_id HAVING COUNT(*) > 1)").fetchone()[0]
    conn.close()
    return two_seats, two_people


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, help="後端使用的測試資料庫路徑（SEAT_DB_PATH）")
    ap.add_argument("--base", default="http://127.0.0.1:8766")
    ap.add_argument("--users", type=int, default=100)
    ap.add_argument("--sse", type=int, default=100)
    ap.add_argument("--only-herd", action="store_true", help="只跑基準、搶座位與尖峰情境（比較修改前後用）")
    a = ap.parse_args()
    if a.db.replace("\\", "/").endswith("backend/data/seats.db"):
        sys.exit("拒絕執行：請使用獨立的測試資料庫，不要指向 backend/data/seats.db")
    check_hash_format(a.base)
    headers, free = provision(a.db, a.users + 1)
    assert len(free) >= a.users + 2, "空位不足"
    users, writer = headers[:a.users], headers[-1]
    failures = []

    rec = baseline(a.base, users[0])
    rec.report("1. 基準延遲（單一使用者、無併發）")

    res = race_one_seat(a.base, users, free[0])
    wins = sum(1 for s, _ in res if s == 201)
    taken = sum(1 for s, c in res if s == 409 and c == "SEAT_TAKEN")
    other = [(s, c) for s, c in res if s != 201 and not (s == 409 and c == "SEAT_TAKEN")]
    print(f"\n== 2. {len(users)} 人同時搶同一個座位：成功 {wins}、SEAT_TAKEN {taken}、其他 {other[:5]}")
    if wins != 1 or other:
        failures.append("搶座位結果不是恰好 1 人成功")

    rec = herd(a.base, users, writer, free[a.users + 1])
    rec.report(f"3a. 尖峰：1 次寫入後 {len(users)} 人同時重抓中正座位圖（3 輪）")
    errs = sum(1 for rows in rec.data.values() for ms, st in rows if st >= 500 or st == 0)
    if errs:
        failures.append(f"尖峰情境有 {errs} 個 5xx／連線錯誤")
    if a.only_herd:
        sys.exit(1 if failures else 0)

    rec, elapsed = full_flow(a.base, users, free[1:a.users + 1])
    rec.report(f"3b. {len(users)} 人同時完整流程（總耗時 {elapsed:.1f} 秒）")
    errs = sum(1 for rows in rec.data.values() for ms, st in rows if st >= 500 or st == 0)
    if errs:
        failures.append(f"完整流程有 {errs} 個 5xx／連線錯誤")

    got, rec = sse_test(a.base, users, writer, free[a.users + 1], a.sse)
    ok = [g for g in got if isinstance(g, float)]
    bad = [g for g in got if not isinstance(g, float)]
    print(f"\n== 4. SSE：{a.sse} 條連線，收到 change {len(ok)} 條，未收到／錯誤 {len(bad)} 條 {bad[:5]}")
    if ok:
        print(f"   通知延遲 平均 {statistics.mean(ok):.0f} ms、p95 {pct(ok, 95):.0f} ms、最大 {max(ok):.0f} ms")
    rec.report(f"   SSE {a.sse} 條連線開著時的 API 延遲")
    if bad:
        failures.append(f"{len(bad)} 條 SSE 連線沒有收到更新")

    two_seats, two_people = invariants(a.db)
    print(f"\n== 5. 資料庫檢查：一人兩席 {two_seats} 筆、一位兩人 {two_people} 筆")
    if two_seats or two_people:
        failures.append("資料庫不變條件被破壞")

    print("\n結果：" + ("全部通過" if not failures else "失敗 → " + "；".join(failures)))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
