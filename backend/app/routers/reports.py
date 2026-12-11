from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import services
from ..db import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/api/reports", tags=["reports"])


class ReportIn(BaseModel):
    session_id: int
    note: str | None = Field(default=None, max_length=200)   # 選填：補充說明（例如桌上留有哪些物品）


@router.post("", status_code=201)
def create_report(body: ReportIn, user=Depends(get_current_user), conn=Depends(get_db)):
    # 檢舉者身分來自登入權杖，不接受前端傳入 reporter_id
    return services.file_report(conn, user, body.session_id, body.note)
