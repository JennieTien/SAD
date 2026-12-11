from fastapi import APIRouter, Depends
from pydantic import BaseModel

from .. import services
from ..db import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


class SitIn(BaseModel):
    # 入座一律要掃描座位上的 QR Code：只接受 qr_token。
    # seat_id 仍可傳入，但只會得到 QR_REQUIRED 錯誤（舊版前端／直接呼叫 API 無法略過掃碼）。
    qr_token: str | None = None
    seat_id: int | None = None
    confirm_switch: bool = False   # 使用者已確認「釋出原座位並換到新座位」


@router.post("", status_code=201)
def sit(body: SitIn, user=Depends(get_current_user), conn=Depends(get_db)):
    return services.sit(conn, user, qr_token=body.qr_token, confirm_switch=body.confirm_switch)


@router.post("/{session_id}/away")
def away(session_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return services.go_away(conn, user, session_id)


@router.post("/{session_id}/return")
def return_seat(session_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return services.return_to_seat(conn, user, session_id)


@router.post("/{session_id}/leave")
def leave(session_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return services.leave(conn, user, session_id)
