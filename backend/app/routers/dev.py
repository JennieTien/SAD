"""示範工具（僅 DEMO_MODE=1 且館員可用）。

真實情境要等 30 分鐘 / 15 分鐘，課堂展示時不實際。這裡提供「快轉」：
把指定 session 的時間戳記往前推，等同時間已經過去，然後立刻執行排程檢查。
這只改變該筆資料的時間，不影響任何商業規則判斷邏輯。正式上線必須關閉 DEMO_MODE。
"""
from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import clock, config, services
from ..db import get_db, transaction
from ..deps import require_admin
from ..errors import ApiError

router = APIRouter(prefix="/api/dev", tags=["demo tools"])


class FastForwardIn(BaseModel):
    minutes: int = Field(ge=1, le=240)


def _require_demo():
    if not config.DEMO_MODE:
        raise ApiError(403, "DEMO_DISABLED", "示範工具已停用")


@router.post("/sessions/{session_id}/fast-forward")
def fast_forward(session_id: int, body: FastForwardIn, admin=Depends(require_admin), conn=Depends(get_db)):
    _require_demo()
    s = services.get_session(conn, session_id)
    if not s or s["status"] == "ended":
        raise ApiError(404, "SESSION_NOT_FOUND", "找不到有效的座位紀錄")

    def shift(v):
        return clock.iso(clock.parse(v) - timedelta(minutes=body.minutes)) if v else None

    with transaction(conn):
        conn.execute(
            "UPDATE seat_session SET started_at = ?, away_since = ?, flagged_at = ?, deadline = ? WHERE session_id = ?",
            (shift(s["started_at"]), shift(s["away_since"]), shift(s["flagged_at"]), shift(s["deadline"]), session_id))
        services.log_action(conn, "admin_demo_fast_forward", user_id=s["user_id"], actor_id=admin["user_id"],
                            session_id=session_id, seat_id=s["seat_id"], detail=f"示範快轉 {body.minutes} 分鐘")
        result = services.sweep(conn)
    return {"session_id": session_id, "shifted_minutes": body.minutes, **result}


@router.post("/reseed")
def reseed(admin=Depends(require_admin)):
    """重新建立示範資料（會清空所有資料）。"""
    _require_demo()
    from ..seed import seed
    seed(reset=True)
    return {"ok": True}
