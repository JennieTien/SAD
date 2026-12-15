"""圖書館管理員端：共用帳號登入、檢舉案件列表、開始處理、釋出座位（對應需求文件第八節驗收標準）。"""
import csv
import threading

import pytest

from app import clock, config, import_seats
from app.routers import staff as staff_router
from conftest import seat_qr

USERNAME, PASSWORD = "library-staff", "test-staff-pass-123"


@pytest.fixture(autouse=True)
def staff_credentials(monkeypatch):
    monkeypatch.setattr(config, "STAFF_USERNAME", USERNAME)
    monkeypatch.setattr(config, "STAFF_PASSWORD", PASSWORD)
    staff_router._failures.clear()
    yield
    staff_router._failures.clear()


@pytest.fixture
def staff(client):
    res = client.post("/api/staff/login", json={"username": USERNAME, "password": PASSWORD})
    assert res.status_code == 200, res.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def overdue_report(client, users, free_seat):
    """A 入座 → 暫離 → 超過 60 分鐘 → B 檢舉（附補充說明）。回傳 (report_id, session_id, seat_id)。"""
    seat_id = free_seat()
    sid = client.post("/api/sessions", json={"qr_token": seat_qr(seat_id)}, headers=users["A"]).json()["session_id"]
    assert client.post(f"/api/sessions/{sid}/away", headers=users["A"]).status_code == 200
    clock.advance(minutes=config.AWAY_LIMIT_MINUTES + 1)
    res = client.post("/api/reports", json={"session_id": sid, "note": "桌上有筆電和水壺"}, headers=users["B"])
    assert res.status_code == 201, res.text
    return res.json()["report_id"], sid, seat_id


def seat_state(client, headers, seat_id):
    for lib in client.get("/api/libraries", headers=headers).json()["libraries"]:
        for s in client.get(f"/api/libraries/{lib['library_id']}/seats", headers=headers).json()["seats"]:
            if s["seat_id"] == seat_id:
                return s
    raise AssertionError("seat not found")


# ---------------------------------------------------------------- 登入與權限

def test_login_with_shared_credentials(client):
    res = client.post("/api/staff/login", json={"username": USERNAME, "password": PASSWORD})
    assert res.status_code == 200 and res.json()["name"] == staff_router.STAFF_ACCOUNT_NAME
    assert config.STAFF_COOKIE_NAME in res.cookies                 # 與學生端不同的 cookie
    assert client.get("/api/staff/me").status_code == 200          # 以 cookie 登入
    # 同一組帳密可以重複登入（多位管理員共用）
    other = client.post("/api/staff/login", json={"username": USERNAME, "password": PASSWORD})
    assert other.status_code == 200 and other.json()["token"] != res.json()["token"]


def test_login_rejects_wrong_credentials_and_locks_out(client):
    for _ in range(config.STAFF_LOGIN_MAX_FAILURES):
        res = client.post("/api/staff/login", json={"username": USERNAME, "password": "wrong"})
        assert res.status_code == 401 and res.json()["error"]["code"] == "INVALID_CREDENTIALS"
    res = client.post("/api/staff/login", json={"username": USERNAME, "password": PASSWORD})
    assert res.status_code == 429                                  # 錯誤太多次：暫時鎖定
    assert client.post("/api/staff/login", json={"username": "x", "password": PASSWORD}).status_code == 429


def test_login_disabled_without_env(client, monkeypatch):
    monkeypatch.setattr(config, "STAFF_PASSWORD", "")
    res = client.post("/api/staff/login", json={"username": USERNAME, "password": ""})
    assert res.status_code in (422, 503)
    res = client.post("/api/staff/login", json={"username": USERNAME, "password": "anything"})
    assert res.status_code == 503 and res.json()["error"]["code"] == "STAFF_LOGIN_NOT_CONFIGURED"


def test_unauthenticated_and_wrong_scope_are_rejected(client, users, staff):
    for method, path in [("get", "/api/staff/me"), ("get", "/api/staff/reports"), ("get", "/api/staff/reports/1"),
                         ("post", "/api/staff/reports/1/start"), ("post", "/api/staff/reports/1/release")]:
        assert getattr(client, method)(path).status_code == 401, path
        # 學生與館員後台的權杖也不能使用管理員端
        assert getattr(client, method)(path, headers=users["A"]).status_code == 401, path
        assert getattr(client, method)(path, headers=users["admin"]).status_code == 401, path
    # 管理員端權杖只能使用管理員端：不能呼叫學生端或館員後台 API
    assert client.get("/api/me", headers=staff).status_code == 401
    assert client.get("/api/admin/reports", headers=staff).status_code == 401
    assert client.post("/api/sessions", json={"qr_token": seat_qr(1)}, headers=staff).status_code == 401


def test_logout_invalidates_token(client, staff):
    assert client.get("/api/staff/me", headers=staff).status_code == 200
    assert client.post("/api/staff/logout", headers=staff).status_code == 200
    assert client.get("/api/staff/me", headers=staff).status_code == 401


def test_staff_page_is_served(client):
    res = client.get("/staff/")
    assert res.status_code == 200 and "/js/staff.js" in res.text
    assert client.get("/js/staff.js").status_code == 200


# ---------------------------------------------------------------- 案件列表與詳細

def test_report_does_not_release_seat(client, users, overdue_report):
    """使用者提交檢舉時不會直接釋出座位。"""
    _, sid, seat_id = overdue_report
    s = seat_state(client, users["C"], seat_id)
    assert s["status"] == "away" and s["report_count"] == 1
    assert client.post("/api/sessions", json={"qr_token": seat_qr(seat_id)}, headers=users["C"]).json()["error"]["code"] \
        == "SEAT_TAKEN"


def test_list_and_detail(client, users, staff, overdue_report):
    rid, sid, seat_id = overdue_report
    data = client.get("/api/staff/reports", headers=staff).json()
    first = data["items"][0]                                      # 最新的檢舉排第一
    assert first["report_id"] == rid
    times = [x["created_at"] for x in data["items"]]
    assert times == sorted(times, reverse=True)
    assert first["case_status"] == "pending" and first["case_status_label"] == "待處理"
    assert first["seat"]["seat_id"] == seat_id and first["seat"]["zone"] and "floor" in first["seat"]
    assert first["seat"]["library_name"] == "中正圖書館"
    assert first["owner"]["name"] == "測試學生 A" and first["reporter_note"] == "桌上有筆電和水壺"
    assert first["session"]["status"] == "away" and first["session"]["away_elapsed_seconds"] >= 3600
    assert first["can_start"] and first["can_release"]
    assert data["counts"]["pending"] >= 1
    # 依狀態篩選
    assert all(x["case_status"] == "pending"
               for x in client.get("/api/staff/reports?status=pending", headers=staff).json()["items"])
    assert all(x["case_status"] == "released"
               for x in client.get("/api/staff/reports?status=released", headers=staff).json()["items"])
    assert client.get("/api/staff/reports?status=rejected", headers=staff).status_code == 422
    # 詳細
    d = client.get(f"/api/staff/reports/{rid}", headers=staff).json()
    assert d["case"]["report_id"] == rid and d["case"]["created_at"]
    assert [l["action"] for l in d["logs"]][:2] == ["sit", "away"]
    assert client.get("/api/staff/reports/999999", headers=staff).status_code == 404


# ---------------------------------------------------------------- 開始處理 → 釋出

def test_full_flow_start_then_release(client, conn, users, staff, overdue_report):
    rid, sid, seat_id = overdue_report

    # 1. 開始處理
    res = client.post(f"/api/staff/reports/{rid}/start", headers=staff)
    assert res.status_code == 200 and res.json()["case_status"] == "processing"
    case = client.get(f"/api/staff/reports/{rid}", headers=staff).json()["case"]
    assert case["case_status_label"] == "處理中" and case["processing_started_at"]
    assert case["can_start"] is False and case["can_release"] is True
    assert client.post(f"/api/staff/reports/{rid}/start", headers=staff).json()["error"]["code"] == "ALREADY_PROCESSING"
    assert seat_state(client, users["C"], seat_id)["status"] == "away"          # 開始處理不改變座位

    # 2. 沒有二次確認不會釋出
    res = client.post(f"/api/staff/reports/{rid}/release", json={}, headers=staff)
    assert res.status_code == 422 and res.json()["error"]["code"] == "CONFIRM_REQUIRED"

    # 3. 確認釋出
    res = client.post(f"/api/staff/reports/{rid}/release", json={"confirm": True}, headers=staff)
    assert res.status_code == 200, res.text
    assert res.json()["case_status"] == "released" and res.json()["seat_status"] == "available"

    # 資料庫：案件、座位紀錄同步更新
    r = conn.execute("SELECT * FROM report WHERE report_id = ?", (rid,)).fetchone()
    assert r["status"] == "upheld" and r["released_at"] and r["processing_started_at"] and r["created_at"]
    assert conn.execute("SELECT COUNT(*) FROM violation WHERE session_id = ? AND revoked_at IS NULL",
                        (sid,)).fetchone()[0] == 1                                  # 被檢舉者記違規一次
    mine = next(x for x in client.get("/api/me/reports", headers=users["B"]).json()["items"] if x["report_id"] == rid)
    assert mine["status"] == "upheld" and mine["reviewed_at"]                       # 檢舉人端：已處理
    res_b = client.get("/api/me", headers=users["B"]).json()["report_results"]
    assert any(x["report_id"] == rid and x["result"] == "released" for x in res_b)  # 檢舉人座位頁面即時顯示
    clock.advance(hours=4)
    assert all(x["report_id"] != rid for x in client.get("/api/me", headers=users["B"]).json()["report_results"])
    clock.advance(hours=-4)
    assert r["created_at"] <= r["processing_started_at"] <= r["released_at"]
    ss = conn.execute("SELECT * FROM seat_session WHERE session_id = ?", (sid,)).fetchone()
    assert ss["status"] == "ended" and ss["end_reason"] == "admin_release" and ss["ended_at"]
    assert conn.execute("SELECT COUNT(*) FROM seat_session WHERE seat_id = ? AND status <> 'ended'",
                        (seat_id,)).fetchone()[0] == 0

    # 使用者端：座位顯示為空位；原使用者沒有座位，舊操作被拒絕
    assert seat_state(client, users["C"], seat_id)["status"] == "available"
    assert client.get("/api/me", headers=users["A"]).json()["current_seat"] is None
    assert client.post(f"/api/sessions/{sid}/return", headers=users["A"]).json()["error"]["code"] == "SEAT_RELEASED"
    assert client.post(f"/api/sessions/{sid}/leave", headers=users["A"]).json()["error"]["code"] == "SEAT_RELEASED"
    assert any(n["type"] == "admin_release"
               for n in client.get("/api/me/notifications", headers=users["A"]).json()["items"])
    # 被檢舉者首頁：/api/me 帶有「座位已釋出」
    rel = client.get("/api/me", headers=users["A"]).json()["seat_released"]
    assert rel["session_id"] == sid and rel["seat_id"] == seat_id and rel["report_id"] == rid and rel["ended_at"]

    # 不能重複釋出；紀錄保留
    again = client.post(f"/api/staff/reports/{rid}/release", json={"confirm": True}, headers=staff)
    assert again.status_code == 409 and again.json()["error"]["code"] == "ALREADY_RELEASED"
    assert client.post(f"/api/staff/reports/{rid}/start", headers=staff).json()["error"]["code"] == "ALREADY_RELEASED"
    kept = client.get("/api/staff/reports?status=released", headers=staff).json()["items"]
    k = next(x for x in kept if x["report_id"] == rid)
    assert k["case_status_label"] == "已釋出" and k["released_at"] and k["processing_started_at"]
    assert k["can_start"] is False and k["can_release"] is False

    # 其他使用者可以重新選擇該座位；新的使用不受舊紀錄影響
    res = client.post("/api/sessions", json={"qr_token": seat_qr(seat_id)}, headers=users["C"])
    assert res.status_code == 201
    assert client.post(f"/api/sessions/{sid}/return", headers=users["A"]).json()["error"]["code"] == "SEAT_RELEASED"
    assert seat_state(client, users["B"], seat_id)["status"] == "occupied"


def test_release_directly_from_pending_records_times(client, conn, users, staff, free_seat, overdue_report):
    rid, _, _ = overdue_report
    assert client.post(f"/api/staff/reports/{rid}/release", json={"confirm": True}, headers=staff).status_code == 200
    r = conn.execute("SELECT processing_started_at, released_at FROM report WHERE report_id = ?", (rid,)).fetchone()
    assert r["processing_started_at"] == r["released_at"]
    # 被檢舉者重新入座後，首頁不再顯示上一次的「座位已釋出」
    assert client.get("/api/me", headers=users["A"]).json()["seat_released"]
    assert client.post("/api/sessions", json={"qr_token": seat_qr(free_seat())}, headers=users["A"]).status_code == 201
    assert client.get("/api/me", headers=users["A"]).json()["seat_released"] is None


def test_start_then_revoke_when_owner_back(client, conn, users, staff, overdue_report):
    """開始處理後，管理員到現場發現被檢舉者已回座：撤銷檢舉，座位改回使用中，不記違規。"""
    rid, sid, seat_id = overdue_report
    client.post(f"/api/staff/reports/{rid}/start", headers=staff)
    case = client.get(f"/api/staff/reports/{rid}", headers=staff).json()["case"]
    assert case["can_release"] is True and case["can_revoke"] is True
    res = client.post(f"/api/staff/reports/{rid}/revoke", json={}, headers=staff)
    assert res.status_code == 422 and res.json()["error"]["code"] == "CONFIRM_REQUIRED"
    res = client.post(f"/api/staff/reports/{rid}/revoke", json={"confirm": True}, headers=staff)
    assert res.status_code == 200, res.text
    assert res.json()["case_status"] == "revoked"
    r = conn.execute("SELECT status, review_action FROM report WHERE report_id = ?", (rid,)).fetchone()
    assert r["status"] == "revoked" and r["review_action"] == "revoke"
    ss = conn.execute("SELECT status, away_since FROM seat_session WHERE session_id = ?", (sid,)).fetchone()
    assert ss["status"] == "occupied" and ss["away_since"] is None
    assert conn.execute("SELECT COUNT(*) FROM violation WHERE session_id = ?", (sid,)).fetchone()[0] == 0
    # 管理端：顯示已處理・檢舉不成立
    case = client.get(f"/api/staff/reports/{rid}", headers=staff).json()["case"]
    assert case["case_status"] == "revoked" and case["case_status_label"] == "已處理・檢舉不成立"
    assert case["reviewed_at"] and "不記違規" in case["ended_reason"]
    assert not case["can_start"] and not case["can_release"] and not case["can_revoke"]
    listed = client.get("/api/staff/reports?status=revoked", headers=staff).json()
    assert listed["items"][0]["report_id"] == rid and listed["counts"]["revoked"] >= 1
    assert all(x["case_status"] == "revoked" for x in listed["items"])
    assert all(x["report_id"] != rid
               for x in client.get("/api/staff/reports?status=ended", headers=staff).json()["items"])
    assert seat_state(client, users["C"], seat_id)["status"] == "occupied"
    assert any(n["type"] == "report_revoked"
               for n in client.get("/api/me/notifications", headers=users["A"]).json()["items"])
    # 被檢舉者的座位頁面：目前座位帶有 report_revoked（檢舉不成立）
    cur = client.get("/api/me", headers=users["A"]).json()["current_seat"]
    assert cur["status"] == "occupied" and cur["report_count"] == 0
    assert cur["report_revoked"]["report_id"] == rid and cur["report_revoked"]["reviewed_at"]
    # 被檢舉者端：被檢舉紀錄顯示檢舉不成立（不含檢舉人資訊），並收到「檢舉不成立」通知
    recv = next(x for x in client.get("/api/me/reports", headers=users["A"]).json()["received"]
                if x["report_id"] == rid)
    assert recv["status"] == "revoked" and recv["reviewed_at"] and "reporter_id" not in recv
    assert any(n["type"] == "report_revoked" and n["title"] == "檢舉不成立"
               for n in client.get("/api/me/notifications", headers=users["A"]).json()["items"])
    # 檢舉人端：檢舉紀錄顯示已處理（revoked），並收到通知
    mine = next(x for x in client.get("/api/me/reports", headers=users["B"]).json()["items"] if x["report_id"] == rid)
    assert mine["status"] == "revoked" and mine["reviewed_at"]
    # 檢舉人的座位頁面：/api/me 帶有「檢舉已處理・不成立」
    res_b = client.get("/api/me", headers=users["B"]).json()["report_results"]
    assert any(x["report_id"] == rid and x["result"] == "not_established" and x["seat_id"] == seat_id for x in res_b)
    assert any(n["type"] == "report_revoked" and "已處理" in n["title"]
               for n in client.get("/api/me/notifications", headers=users["B"]).json()["items"])
    # 已結束的案件不能再撤銷或釋出
    assert client.post(f"/api/staff/reports/{rid}/revoke", json={"confirm": True}, headers=staff).status_code == 409
    assert client.post(f"/api/staff/reports/{rid}/release", json={"confirm": True}, headers=staff).status_code == 409
    # 原使用者可以正常繼續操作；再次暫離後不再顯示上一次的「檢舉不成立」
    assert client.post(f"/api/sessions/{sid}/away", headers=users["A"]).status_code == 200
    assert client.get("/api/me", headers=users["A"]).json()["current_seat"]["report_revoked"] is None


def test_user_returns_before_staff_ends_case(client, users, staff, overdue_report):
    """管理員處理前使用者已回座：檢舉自動解除（原有規則不變），案件顯示為已結束且無法釋出。"""
    rid, sid, seat_id = overdue_report
    client.post(f"/api/staff/reports/{rid}/start", headers=staff)
    assert client.post(f"/api/sessions/{sid}/return", headers=users["A"]).status_code == 200
    case = client.get(f"/api/staff/reports/{rid}", headers=staff).json()["case"]
    assert case["case_status"] == "ended" and "回座" in case["ended_reason"]
    assert case["can_release"] is False
    res = client.post(f"/api/staff/reports/{rid}/release", json={"confirm": True}, headers=staff)
    assert res.status_code == 409 and res.json()["error"]["code"] == "REPORT_NOT_PENDING"
    assert seat_state(client, users["C"], seat_id)["status"] == "occupied"


def test_concurrent_release_only_once(client, conn, staff, overdue_report):
    """兩位管理員同時按下釋出：只有一次成功，另一次 ALREADY_RELEASED，違規只記一次。"""
    rid, sid, _ = overdue_report
    results = [None, None]
    barrier = threading.Barrier(2)

    def go(k):
        barrier.wait()
        results[k] = client.post(f"/api/staff/reports/{rid}/release", json={"confirm": True}, headers=staff)

    threads = [threading.Thread(target=go, args=(k,)) for k in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r.status_code for r in results) == [200, 409]
    assert conn.execute("SELECT COUNT(*) FROM violation WHERE session_id = ?", (sid,)).fetchone()[0] == 1
    # 資料庫層：釋出時間寫入後不可再改
    with pytest.raises(Exception, match="ALREADY_RELEASED"):
        conn.execute("UPDATE report SET released_at = '2099-01-01T00:00:00+00:00' WHERE report_id = ?", (rid,))


def test_admin_backend_still_works(client, users, overdue_report):
    """原本的館員後台確認檢舉仍可使用，並一樣記錄釋出時間。"""
    rid, _, _ = overdue_report
    res = client.post(f"/api/admin/reports/{rid}/review", json={"action": "confirm"}, headers=users["admin"])
    assert res.status_code == 200 and res.json()["released"] is True


def test_report_note_validation(client, users, free_seat):
    seat_id = free_seat()
    sid = client.post("/api/sessions", json={"qr_token": seat_qr(seat_id)}, headers=users["A"]).json()["session_id"]
    client.post(f"/api/sessions/{sid}/away", headers=users["A"])
    clock.advance(minutes=config.AWAY_LIMIT_MINUTES + 1)
    res = client.post("/api/reports", json={"session_id": sid, "note": "x" * 201}, headers=users["B"])
    assert res.status_code == 422
    assert client.post("/api/reports", json={"session_id": sid}, headers=users["B"]).status_code == 201   # 可不填


# ---------------------------------------------------------------- 座位樓層（CSV 匯入）

def test_import_floor_column(conn, fresh_db, tmp_path):
    # 法學院目前的座位（座位數依 seed 的平面圖而定），全部改成 3F
    rows = [["law", r["seat_no"], "閱覽區", r["pos_row"], r["pos_col"], "3F"]
            for r in conn.execute("SELECT s.seat_no, s.pos_row, s.pos_col FROM seat s JOIN library l ON l.library_id = s.library_id "
                                  "WHERE l.code = 'law'")]
    path = tmp_path / "with_floor.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["library", "seat_no", "zone", "pos_row", "pos_col", "floor"])
        w.writerows(rows)
    import_seats.import_csv(path, path=fresh_db)
    floor = lambda: conn.execute("SELECT DISTINCT floor FROM seat s JOIN library l ON l.library_id = s.library_id "
                                 "WHERE l.code = 'law' AND s.is_active = 1").fetchall()
    assert [r[0] for r in floor()] == ["3F"]
    # 沒有 floor 欄位的 CSV：樓層維持不變
    path2 = tmp_path / "no_floor.csv"
    with open(path2, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["library", "seat_no", "zone", "pos_row", "pos_col"])
        w.writerows([r[:5] for r in rows])
    import_seats.import_csv(path2, path=fresh_db)
    assert [r[0] for r in floor()] == ["3F"]
