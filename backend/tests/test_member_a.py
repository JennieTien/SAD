"""成員 A 必做項目的測試：座位 CSV 匯入工具、QR token 重新產生。"""
import csv
import re
from pathlib import Path

import pytest

from app import import_seats, seed
from app.import_seats import ImportError_
from conftest import seat_qr

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "seats_law_example.csv"


def write_csv(tmp_path, rows, name="seats.csv", header=("library", "seat_no", "zone", "pos_row", "pos_col")):
    path = tmp_path / name
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if header:
            w.writerow(header)
        w.writerows(rows)
    return path


def snapshot(conn):
    """座位與館別的完整快照，用來證明失敗時資料庫完全沒變。"""
    seats = conn.execute("SELECT seat_id, library_id, seat_no, qr_token, zone, pos_row, pos_col, is_active "
                         "FROM seat ORDER BY seat_id").fetchall()
    libs = conn.execute("SELECT library_id, total_seats, layout_cols FROM library ORDER BY library_id").fetchall()
    return [tuple(r) for r in seats], [tuple(r) for r in libs]


def law_seat(conn, seat_no):
    return conn.execute("SELECT s.* FROM seat s JOIN library l ON l.library_id = s.library_id "
                        "WHERE l.code = 'law' AND s.seat_no = ?", (str(seat_no),)).fetchone()


def law_id(conn):
    return conn.execute("SELECT library_id FROM library WHERE code = 'law'").fetchone()[0]


def seat_count(conn):
    return conn.execute("SELECT COUNT(*) FROM seat").fetchone()[0]


def law_rows(conn):
    """法學院目前的座位配置（CSV 列），座位數與位置依 seed 的平面圖而定，不寫死。"""
    return [["law", r["seat_no"], r["zone"] or "", r["pos_row"], r["pos_col"]]
            for r in conn.execute("SELECT seat_no, zone, pos_row, pos_col FROM seat WHERE library_id = ? "
                                  "ORDER BY CAST(seat_no AS INTEGER)", (law_id(conn),))]


def demo_zone_csv(conn, tmp_path, name="demo_zones.csv"):
    """把法學院座位改成「示範 A 區／示範 B 區」（前半 A、後半 B），位置不變。"""
    rows = law_rows(conn)
    half = len(rows) // 2
    for k, r in enumerate(rows):
        r[2] = "示範 A 區" if k < half else "示範 B 區"
    return write_csv(tmp_path, rows, name), rows


# ---------------------------------------------------------------- CSV 匯入：成功情境

def test_import_csv_updates_layout_and_keeps_qr(conn, fresh_db, tmp_path, client, users):
    before_token = law_seat(conn, 1)["qr_token"]
    before_available = client.get(f"/api/libraries/{law_id(conn)}/seats", headers=users["A"]).json()["library"]["available"]
    path, rows = demo_zone_csv(conn, tmp_path)
    n = len(rows)
    result = import_seats.import_csv(path, path=fresh_db)
    assert result.inserted == 0 and result.updated + result.unchanged == n and result.updated > 0
    assert result.libraries == {"法學院圖書館": n}

    s1 = law_seat(conn, 1)
    assert s1["zone"] == "示範 A 區"
    assert s1["qr_token"] == before_token            # 既有座位的 QR Code 不變，不需重印
    assert law_seat(conn, rows[-1][1])["zone"] == "示範 B 區"
    lib = conn.execute("SELECT total_seats, layout_cols FROM library WHERE code = 'law'").fetchone()
    assert (lib["total_seats"], lib["layout_cols"]) == (n, max(r[4] for r in rows))

    # API 與座位圖立即反映新配置；使用中的座位狀態不受影響
    data = client.get(f"/api/libraries/{law_id(conn)}/seats", headers=users["A"]).json()
    assert data["library"]["layout_cols"] == max(r[4] for r in rows)
    assert {s["zone"] for s in data["seats"]} == {"示範 A 區", "示範 B 區"}
    assert data["library"]["available"] == before_available


def test_sample_csv_is_valid(tmp_path):
    """範例 CSV 本身格式正確（座位數與 seed 的平面圖不同，只檢查格式）。"""
    rows = import_seats.read_csv(SAMPLE)
    assert len(rows) == 24 and {r["library"] for r in rows} == {"law"}


def test_import_new_seat_gets_random_token_and_is_usable(conn, fresh_db, tmp_path, client, users):
    rows = law_rows(conn)
    n = len(rows)
    new_no = str(n + 1000)
    rows.append(["法學院圖書館", new_no, "新增區", max(r[3] for r in rows) + 1, 1])   # 也可以用完整館名
    result = import_seats.import_csv(write_csv(tmp_path, rows), path=fresh_db)
    assert result.inserted == 1
    s25 = law_seat(conn, new_no)
    assert s25["is_active"] == 1 and len(s25["qr_token"]) >= 20
    assert conn.execute("SELECT total_seats FROM library WHERE code = 'law'").fetchone()[0] == n + 1
    res = client.post("/api/sessions", json={"qr_token": seat_qr(s25["seat_id"])}, headers=users["A"])
    assert res.status_code == 201


def test_import_swapping_positions(conn, fresh_db, tmp_path):
    rows = [["law", n, "", (n - 1) // 6 + 1, (n - 1) % 6 + 1] for n in range(1, 25)]
    rows[0][3:], rows[1][3:] = [1, 2], [1, 1]          # 1 號與 2 號互換位置
    import_seats.import_csv(write_csv(tmp_path, rows), path=fresh_db)
    assert (law_seat(conn, 1)["pos_col"], law_seat(conn, 2)["pos_col"]) == (2, 1)


def test_export_then_import_is_noop(conn, fresh_db, tmp_path):
    out = tmp_path / "export.csv"
    total = seat_count(conn)
    assert import_seats.export_csv(out, path=fresh_db) == total
    before = snapshot(conn)
    result = import_seats.import_csv(out, path=fresh_db)
    assert result.unchanged == total and result.inserted == result.updated == result.deactivated == 0
    assert snapshot(conn) == before


def test_dry_run_writes_nothing(conn, fresh_db, tmp_path):
    path, _ = demo_zone_csv(conn, tmp_path)
    before = snapshot(conn)
    result = import_seats.import_csv(path, path=fresh_db, dry_run=True)
    assert result.dry_run and result.updated > 0
    assert snapshot(conn) == before


# ---------------------------------------------------------------- 停用未列出的座位

def test_deactivate_missing_seats(conn, fresh_db, tmp_path, client, users):
    lib = law_id(conn)
    free = [r[0] for r in conn.execute(
        "SELECT s.seat_no FROM seat s WHERE s.library_id = ? AND NOT EXISTS (SELECT 1 FROM seat_session ss "
        "WHERE ss.seat_id = s.seat_id AND ss.status <> 'ended') ORDER BY CAST(s.seat_no AS INTEGER)", (lib,))]
    removed = free[0]
    keep = [r for r in conn.execute("SELECT seat_no, pos_row, pos_col FROM seat WHERE library_id = ?", (lib,))
            if r["seat_no"] != removed]
    rows = [["law", r["seat_no"], "", r["pos_row"], r["pos_col"]] for r in keep]
    result = import_seats.import_csv(write_csv(tmp_path, rows), path=fresh_db, deactivate_missing=True)
    assert result.deactivated == 1 and result.libraries == {"法學院圖書館": len(keep)}

    seat = law_seat(conn, removed)
    assert seat["is_active"] == 0
    seats = client.get(f"/api/libraries/{lib}/seats", headers=users["A"]).json()["seats"]
    assert removed not in {s["seat_no"] for s in seats}                 # 座位圖不再顯示
    res = client.post("/api/sessions", json={"qr_token": seat_qr(seat["seat_id"])}, headers=users["A"])
    assert res.status_code == 404 and res.json()["error"]["code"] == "SEAT_NOT_FOUND"   # 不能入座
    assert client.get(f"/api/seats/qr/{seat['qr_token']}", headers=users["A"]).status_code == 404

    # 再匯入一次完整 CSV（含該座位）即可重新啟用
    rows.append(["law", removed, "", max(r[3] for r in rows) + 1, 1])
    result = import_seats.import_csv(write_csv(tmp_path, rows, "again.csv"), path=fresh_db)
    assert result.reactivated == 1 and law_seat(conn, removed)["is_active"] == 1


def test_cannot_deactivate_seat_in_use(conn, fresh_db, tmp_path):
    lib = law_id(conn)
    used = conn.execute("SELECT s.seat_no FROM seat s JOIN seat_session ss ON ss.seat_id = s.seat_id "
                        "WHERE s.library_id = ? AND ss.status <> 'ended' LIMIT 1", (lib,)).fetchone()[0]
    rows = [["law", r["seat_no"], "", r["pos_row"], r["pos_col"]]
            for r in conn.execute("SELECT * FROM seat WHERE library_id = ?", (lib,)) if r["seat_no"] != used]
    before = snapshot(conn)
    with pytest.raises(ImportError_, match="目前有人使用"):
        import_seats.import_csv(write_csv(tmp_path, rows), path=fresh_db, deactivate_missing=True)
    assert snapshot(conn) == before


# ---------------------------------------------------------------- CSV 匯入：錯誤情境（一律不寫入任何資料）

@pytest.mark.parametrize("rows,expected", [
    ([["law", "1", "", 1, 1], ["law", "1", "", 1, 2]], "座位編號「1」重複（與第 2 行相同）"),
    ([["law", "1", "", 1, 1], ["law", "2", "", 1, 1]], "位置（列 1, 欄 1）重複"),
    ([["unknown", "1", "", 1, 1]], "找不到圖書館「unknown」"),
    ([["law", "1", "", "a", 1]], "pos_row / pos_col 必須是正整數"),
    ([["law", "1", "", 0, 1]], "pos_row / pos_col 必須是正整數"),
    ([["law", "", "", 1, 1]], "座位編號不可空白"),
    ([], "CSV 沒有任何座位資料"),
])
def test_invalid_csv_is_rejected_without_changes(conn, fresh_db, tmp_path, rows, expected):
    before = snapshot(conn)
    with pytest.raises(ImportError_) as exc:
        import_seats.import_csv(write_csv(tmp_path, rows), path=fresh_db)
    assert any(expected in e for e in exc.value.errors), exc.value.errors
    assert snapshot(conn) == before


def test_missing_column(tmp_path, fresh_db):
    path = write_csv(tmp_path, [["law", "1", 1, 1]], header=("library", "seat_no", "pos_row", "pos_col"))
    with pytest.raises(ImportError_, match="缺少欄位：zone"):
        import_seats.import_csv(path, path=fresh_db)


def test_error_in_one_library_rolls_back_other_library(conn, fresh_db, tmp_path):
    # 達賢的變更本身合法、會先寫入；法學院在寫入階段發生位置衝突 → 整批（含達賢）回滾
    s2 = law_seat(conn, 2)
    rows = [["daxian", "1", "新區域", 1, 1],
            ["law", "1", "", s2["pos_row"], s2["pos_col"]]]
    before = snapshot(conn)
    with pytest.raises(ImportError_):
        import_seats.import_csv(write_csv(tmp_path, rows), path=fresh_db)
    assert snapshot(conn) == before


def test_position_conflict_with_unlisted_seat(conn, fresh_db, tmp_path):
    # 只列出 1 號並把它移到 2 號的位置；2 號未列出也未停用 → 衝突，整批回滾
    s2 = law_seat(conn, 2)
    before = snapshot(conn)
    with pytest.raises(ImportError_, match="已被未列入 CSV 的座位使用"):
        import_seats.import_csv(write_csv(tmp_path, [["law", "1", "", s2["pos_row"], s2["pos_col"]]]), path=fresh_db)
    assert snapshot(conn) == before


def test_cli(conn, fresh_db, tmp_path, monkeypatch, capsys):
    out = tmp_path / "cli.csv"
    assert import_seats.main(["--export", str(out)]) == 0
    demo, _ = demo_zone_csv(conn, tmp_path)
    assert import_seats.main([str(demo), "--dry-run"]) == 0
    assert "預覽" in capsys.readouterr().out
    bad = write_csv(tmp_path, [["law", "1", "", 1, 1], ["law", "1", "", 1, 2]], "bad.csv")
    assert import_seats.main([str(bad)]) == 1
    assert "資料庫未做任何變更" in capsys.readouterr().err


# ---------------------------------------------------------------- QR token 重新產生

def test_regen_qr_tokens(conn, fresh_db, client, users):
    old = dict(conn.execute("SELECT seat_id, qr_token FROM seat").fetchall())
    total = seat_count(conn)
    assert seed.regenerate_qr_tokens(path=fresh_db) == total
    new = dict(conn.execute("SELECT seat_id, qr_token FROM seat").fetchall())

    assert len(set(new.values())) == total                        # 每個 token 都不同
    assert all(new[i] != old[i] for i in old)                    # 全部都換掉了
    assert all(len(t) >= 20 and re.fullmatch(r"[A-Za-z0-9_-]+", t) for t in new.values())
    # 不可預測：不再是 seed 的「館別代碼前兩碼 + 12 位十六進位」格式
    assert not any(re.fullmatch(r"[a-z]{2}[0-9a-f]{12}", t) for t in new.values())

    seat_id = next(iter(old))
    assert client.get(f"/api/seats/qr/{old[seat_id]}", headers=users["A"]).status_code == 404   # 舊 QR 失效
    res = client.get(f"/api/seats/qr/{new[seat_id]}", headers=users["A"])
    assert res.status_code == 200 and res.json()["seat"]["seat_id"] == seat_id


def test_regen_qr_twice_gives_different_tokens(conn, fresh_db):
    seed.regenerate_qr_tokens(path=fresh_db)
    first = dict(conn.execute("SELECT seat_id, qr_token FROM seat").fetchall())
    seed.regenerate_qr_tokens(path=fresh_db)
    second = dict(conn.execute("SELECT seat_id, qr_token FROM seat").fetchall())
    assert all(first[i] != second[i] for i in first)


def test_regen_qr_keeps_active_sessions(conn, fresh_db):
    before = conn.execute("SELECT COUNT(*) FROM seat_session WHERE status <> 'ended'").fetchone()[0]
    seed.regenerate_qr_tokens(path=fresh_db)
    assert conn.execute("SELECT COUNT(*) FROM seat_session WHERE status <> 'ended'").fetchone()[0] == before
