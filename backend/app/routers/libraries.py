from fastapi import APIRouter, Depends
from fastapi.responses import Response

from .. import clock, config, services
from ..db import get_db
from ..deps import get_current_user
from ..errors import ApiError

router = APIRouter(prefix="/api", tags=["libraries"])


def rules() -> dict:
    return {"away_limit_minutes": config.AWAY_LIMIT_MINUTES,
            "demo_mode": config.DEMO_MODE}


@router.get("/libraries")
def list_libraries(user=Depends(get_current_user), conn=Depends(get_db)):
    services.run_sweep(conn)
    return {"server_time": clock.iso(clock.now()), "libraries": services.library_summaries(conn)}


@router.get("/libraries/{library_id}/seats")
def library_seats(library_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    services.run_sweep(conn)
    # 中正有上千個座位：與觀看者無關的部分由所有人共用快取，直接輸出 JSON bytes（見 services.library_seats_json）
    body = services.library_seats_json(conn, library_id, user, rules())
    if body is None:
        raise ApiError(404, "LIBRARY_NOT_FOUND", "找不到此圖書館")
    return Response(content=body, media_type="application/json")


@router.get("/seats/qr/{qr_token}")
def seat_by_qr(qr_token: str, user=Depends(get_current_user), conn=Depends(get_db)):
    """掃描座位 QR Code 後，前端以此 API 取得座位資訊並請使用者確認入座。"""
    services.run_sweep(conn)
    seat = conn.execute(
        "SELECT s.seat_id, s.seat_no, s.library_id, l.name AS library_name FROM seat s "
        "JOIN library l ON l.library_id = s.library_id WHERE s.qr_token = ? AND s.is_active = 1",
        (qr_token,)).fetchone()
    if not seat:
        raise ApiError(404, "SEAT_NOT_FOUND", "QR Code 無效或座位已停用")
    seats = services.seats_for_library(conn, seat["library_id"], user)
    state = next(s for s in seats if s["seat_id"] == seat["seat_id"])
    return {"server_time": clock.iso(clock.now()), "library_id": seat["library_id"],
            "library_name": seat["library_name"], "seat": state}
