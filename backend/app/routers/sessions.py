from fastapi import APIRouter, Depends
from pydantic import BaseModel, model_validator

from .. import services
from ..db import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


class SitIn(BaseModel):
    seat_id: int | None = None
    qr_token: str | None = None
    confirm_switch: bool = False   # 使用者已確認「釋出原座位並換到新座位」

    @model_validator(mode="after")
    def _one_target(self):
        if (self.seat_id is None) == (self.qr_token is None):
            raise ValueError("seat_id 與 qr_token 必須擇一提供")
        return self


@router.post("", status_code=201)
def sit(body: SitIn, user=Depends(get_current_user), conn=Depends(get_db)):
    return services.sit(conn, user, seat_id=body.seat_id, qr_token=body.qr_token,
                        confirm_switch=body.confirm_switch)


@router.post("/{session_id}/away")
def away(session_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return services.go_away(conn, user, session_id)


@router.post("/{session_id}/return")
def return_seat(session_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return services.return_to_seat(conn, user, session_id)


@router.post("/{session_id}/leave")
def leave(session_id: int, user=Depends(get_current_user), conn=Depends(get_db)):
    return services.leave(conn, user, session_id)
