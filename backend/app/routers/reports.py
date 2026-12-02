from fastapi import APIRouter, Depends
from pydantic import BaseModel

from .. import services
from ..db import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/api/reports", tags=["reports"])


class ReportIn(BaseModel):
    session_id: int


@router.post("", status_code=201)
def create_report(body: ReportIn, user=Depends(get_current_user), conn=Depends(get_db)):
    # 檢舉者身分來自登入權杖，不接受前端傳入 reporter_id
    return services.file_report(conn, user, body.session_id)
