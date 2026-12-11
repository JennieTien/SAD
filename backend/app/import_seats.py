"""座位配置匯入／匯出工具。

用途：取得各館實際平面圖後，用 CSV 取代 seed 的示範排列。

    python -m app.import_seats seats.csv                     # 匯入（新增或更新座位）
    python -m app.import_seats seats.csv --dry-run           # 只檢查並顯示將會發生的變更，不寫入
    python -m app.import_seats seats.csv --deactivate-missing  # CSV 中有出現的館別，未列出的座位一律停用
    python -m app.import_seats --export current.csv          # 匯出目前所有啟用中的座位（可用 Excel 編輯後再匯入）

CSV 欄位（第一列為標題，UTF-8，可用 Excel 另存「CSV UTF-8」）：

    library,seat_no,zone,pos_row,pos_col[,floor]
    law,1,閱覽區 A,1,1,2F

- library：圖書館代碼（zhongzheng / daxian / commerce / law / social）或完整名稱（例如「法學院圖書館」）
- seat_no：座位編號（同一館不可重複）
- zone：區域名稱（可空白）
- pos_row / pos_col：座位圖上的列與欄（正整數，同一館同一位置不可重複）
- floor：樓層（選填欄位，例如 2F；顯示在管理員端的檢舉案件）。CSV 沒有這一欄時，既有座位的樓層不變。

規則：
- 以（館別, 座位編號）比對：已存在的座位更新區域與位置，QR token 不變；新座位自動以 secrets 產生 QR token。
- 全部資料先驗證，任何一列有錯就不寫入任何資料（整筆交易）。
- 停用座位時，若該座位目前有人使用，整批匯入失敗。
- 匯入後自動更新 library.total_seats（啟用座位數）與 layout_cols（最大欄數）。
"""
import argparse
import csv
import secrets
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import db

REQUIRED_COLUMNS = ("library", "seat_no", "zone", "pos_row", "pos_col")
OPTIONAL_COLUMNS = ("floor",)


class ImportError_(Exception):
    """匯入資料有誤。errors 為所有錯誤訊息（含 CSV 行號）。"""

    def __init__(self, errors: list[str]):
        super().__init__("\n".join(errors))
        self.errors = errors


@dataclass
class SeatRow:
    line: int
    library_id: int
    library_name: str
    seat_no: str
    zone: str | None
    pos_row: int
    pos_col: int
    floor: str | None = None
    floor_given: bool = False      # CSV 有 floor 欄位時才更新樓層


@dataclass
class ImportResult:
    inserted: int = 0
    updated: int = 0
    reactivated: int = 0
    unchanged: int = 0
    deactivated: int = 0
    libraries: dict = field(default_factory=dict)   # 館名 → 匯入後啟用座位數
    dry_run: bool = False

    def summary(self) -> str:
        head = "【預覽，未寫入】" if self.dry_run else "匯入完成"
        libs = "、".join(f"{k} {v} 席" for k, v in self.libraries.items())
        return (f"{head}：新增 {self.inserted}、更新 {self.updated}、重新啟用 {self.reactivated}、"
                f"未變更 {self.unchanged}、停用 {self.deactivated}。{libs}")


def new_qr_token() -> str:
    """正式環境的 QR token：不可預測。"""
    return secrets.token_urlsafe(16)


# ---------------------------------------------------------------------------
# 讀取與驗證
# ---------------------------------------------------------------------------

def read_csv(path: str | Path) -> list[dict]:
    # utf-8-sig：相容 Excel 另存的 BOM
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        header = [h.strip() for h in (reader.fieldnames or [])]
        missing = [c for c in REQUIRED_COLUMNS if c not in header]
        if missing:
            raise ImportError_([f"CSV 缺少欄位：{', '.join(missing)}（需要 {', '.join(REQUIRED_COLUMNS)}）"])
        rows = []
        for raw in reader:
            row = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
            if not any(row.values()):
                continue   # 略過空白列
            row["_line"] = reader.line_num
            rows.append(row)
    return rows


def validate(conn, rows: list[dict]) -> list[SeatRow]:
    libs = conn.execute("SELECT library_id, code, name FROM library").fetchall()
    lookup = {}
    for lib in libs:
        lookup[lib["code"].lower()] = lib
        lookup[lib["name"]] = lib

    errors: list[str] = []
    seats: list[SeatRow] = []
    seen_no: dict[tuple, int] = {}
    seen_pos: dict[tuple, int] = {}
    if not rows:
        errors.append("CSV 沒有任何座位資料")

    for r in rows:
        line = r["_line"]
        lib = lookup.get(r["library"]) or lookup.get(r["library"].lower())
        if not lib:
            errors.append(f"第 {line} 行：找不到圖書館「{r['library']}」")
            continue
        seat_no = r["seat_no"]
        if not seat_no:
            errors.append(f"第 {line} 行：座位編號不可空白")
            continue
        if len(seat_no) > 20:
            errors.append(f"第 {line} 行：座位編號過長（最多 20 字）")
            continue
        try:
            pos_row, pos_col = int(r["pos_row"]), int(r["pos_col"])
            if pos_row < 1 or pos_col < 1:
                raise ValueError
        except ValueError:
            errors.append(f"第 {line} 行：pos_row / pos_col 必須是正整數（目前為「{r['pos_row']}」「{r['pos_col']}」）")
            continue

        key_no = (lib["library_id"], seat_no)
        if key_no in seen_no:
            errors.append(f"第 {line} 行：{lib['name']} 座位編號「{seat_no}」重複（與第 {seen_no[key_no]} 行相同）")
            continue
        key_pos = (lib["library_id"], pos_row, pos_col)
        if key_pos in seen_pos:
            errors.append(f"第 {line} 行：{lib['name']} 位置（列 {pos_row}, 欄 {pos_col}）重複（與第 {seen_pos[key_pos]} 行相同）")
            continue
        seen_no[key_no] = line
        seen_pos[key_pos] = line
        floor = (r.get("floor") or None) if "floor" in r else None
        if floor and len(floor) > 20:
            errors.append(f"第 {line} 行：樓層過長（最多 20 字）")
            continue
        seats.append(SeatRow(line, lib["library_id"], lib["name"], seat_no, r["zone"] or None, pos_row, pos_col,
                             floor=floor, floor_given="floor" in r))

    if errors:
        raise ImportError_(errors)
    return seats


# ---------------------------------------------------------------------------
# 匯入
# ---------------------------------------------------------------------------

def import_rows(conn, seats: list[SeatRow], *, deactivate_missing=False, dry_run=False) -> ImportResult:
    result = ImportResult(dry_run=dry_run)
    by_lib: dict[int, list[SeatRow]] = {}
    for s in seats:
        by_lib.setdefault(s.library_id, []).append(s)

    conn.execute("BEGIN IMMEDIATE")
    try:
        errors: list[str] = []
        for lib_id, rows in by_lib.items():
            existing = {r["seat_no"]: r for r in conn.execute(
                "SELECT * FROM seat WHERE library_id = ?", (lib_id,)).fetchall()}
            in_use = {r[0] for r in conn.execute(
                "SELECT s.seat_no FROM seat s JOIN seat_session ss ON ss.seat_id = s.seat_id "
                "WHERE s.library_id = ? AND ss.status <> 'ended'", (lib_id,)).fetchall()}
            csv_nos = {r.seat_no for r in rows}

            to_deactivate = []
            if deactivate_missing:
                for no, seat in existing.items():
                    if no not in csv_nos and seat["is_active"]:
                        if no in in_use:
                            errors.append(f"{rows[0].library_name} {no} 號座位目前有人使用，不能停用")
                        else:
                            to_deactivate.append(seat)

            # 位置會互換時，直接更新會撞到 UNIQUE(library_id, pos_row, pos_col)；
            # 先把本次要更新／停用的座位移到暫時位置（負數列，不會與正式位置衝突）。
            moving = [existing[r.seat_no]["seat_id"] for r in rows if r.seat_no in existing] + \
                     [s["seat_id"] for s in to_deactivate]
            for seat_id in moving:
                conn.execute("UPDATE seat SET pos_row = ?, pos_col = 0 WHERE seat_id = ?", (-seat_id, seat_id))

            for seat in to_deactivate:
                # 停用座位保留在暫時位置，空出原本的格子；QR token 不變但已無法使用
                conn.execute("UPDATE seat SET is_active = 0 WHERE seat_id = ?", (seat["seat_id"],))
                result.deactivated += 1

            for r in rows:
                old = existing.get(r.seat_no)
                try:
                    if old is None:
                        conn.execute(
                            "INSERT INTO seat(library_id, seat_no, qr_token, zone, pos_row, pos_col, floor, is_active) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                            (lib_id, r.seat_no, new_qr_token(), r.zone, r.pos_row, r.pos_col, r.floor))
                        result.inserted += 1
                    else:
                        floor = r.floor if r.floor_given else old["floor"]
                        conn.execute(
                            "UPDATE seat SET zone = ?, pos_row = ?, pos_col = ?, floor = ?, is_active = 1 "
                            "WHERE seat_id = ?",
                            (r.zone, r.pos_row, r.pos_col, floor, old["seat_id"]))
                        if not old["is_active"]:
                            result.reactivated += 1
                        elif (old["zone"], old["pos_row"], old["pos_col"], old["floor"]) ==                                 (r.zone, r.pos_row, r.pos_col, floor):
                            result.unchanged += 1
                        else:
                            result.updated += 1
                except sqlite3.IntegrityError:
                    errors.append(
                        f"第 {r.line} 行：{r.library_name} 位置（列 {r.pos_row}, 欄 {r.pos_col}）已被未列入 CSV 的座位使用；"
                        f"請在 CSV 中一併列出該館所有座位，或加上 --deactivate-missing")

            # 更新館別資訊：座位總數 = 啟用座位數；座位圖欄數 = 最大欄
            total, max_col = conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(pos_col), 1) FROM seat WHERE library_id = ? AND is_active = 1",
                (lib_id,)).fetchone()
            conn.execute("UPDATE library SET total_seats = ?, layout_cols = ? WHERE library_id = ?",
                         (total, max_col, lib_id))
            result.libraries[rows[0].library_name] = total

        if errors:
            raise ImportError_(errors)
        if dry_run:
            conn.execute("ROLLBACK")
        else:
            # 通知已開啟網頁的使用者重新整理座位圖
            conn.execute("UPDATE app_meta SET value = value + 1 WHERE key = 'state_version'")
            conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return result


def import_csv(csv_path, *, path=None, deactivate_missing=False, dry_run=False) -> ImportResult:
    conn = db.connect(path)
    try:
        seats = validate(conn, read_csv(csv_path))
        return import_rows(conn, seats, deactivate_missing=deactivate_missing, dry_run=dry_run)
    finally:
        conn.close()


def export_csv(out_path, *, path=None) -> int:
    conn = db.connect(path)
    try:
        rows = conn.execute(
            "SELECT l.code, s.seat_no, s.zone, s.pos_row, s.pos_col, s.floor FROM seat s "
            "JOIN library l ON l.library_id = s.library_id WHERE s.is_active = 1 "
            "ORDER BY l.sort_order, l.library_id, s.pos_row, s.pos_col").fetchall()
    finally:
        conn.close()
    # utf-8-sig：讓 Excel 直接開啟不會亂碼
    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(REQUIRED_COLUMNS + OPTIONAL_COLUMNS)
        for r in rows:
            w.writerow([r["code"], r["seat_no"], r["zone"] or "", r["pos_row"], r["pos_col"], r["floor"] or ""])
    return len(rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="匯入／匯出座位配置 CSV")
    parser.add_argument("csv", nargs="?", help="要匯入的 CSV 檔")
    parser.add_argument("--dry-run", action="store_true", help="只驗證並顯示變更，不寫入資料庫")
    parser.add_argument("--deactivate-missing", action="store_true",
                        help="CSV 中出現的館別，未列出的座位一律停用（有人使用時整批失敗）")
    parser.add_argument("--export", metavar="OUT", help="匯出目前啟用中的座位到 CSV")
    args = parser.parse_args(argv)

    db.init_db()
    if args.export:
        n = export_csv(args.export)
        print(f"已匯出 {n} 個座位到 {args.export}")
        return 0
    if not args.csv:
        parser.error("請指定要匯入的 CSV 檔，或使用 --export")
    try:
        result = import_csv(args.csv, deactivate_missing=args.deactivate_missing, dry_run=args.dry_run)
    except ImportError_ as e:
        print("匯入失敗，資料庫未做任何變更：", file=sys.stderr)
        for msg in e.errors:
            print(f"  - {msg}", file=sys.stderr)
        return 1
    print(result.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main())
