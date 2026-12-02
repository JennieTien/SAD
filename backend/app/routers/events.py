"""即時更新：Server-Sent Events。

每次寫入交易都會遞增 app_meta.state_version；此串流每秒檢查一次，
版本改變就通知前端重新抓取資料。版本號存在資料庫中，因此多個
後端程序也能共用。
"""
import asyncio

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from .. import db
from ..deps import get_current_user

router = APIRouter(prefix="/api", tags=["events"])


def _read_version() -> int:
    conn = db.connect()
    try:
        return db.state_version(conn)
    finally:
        conn.close()


@router.get("/events")
async def events(request: Request, user=Depends(get_current_user)):
    async def stream():
        last = None
        idle = 0
        yield "retry: 3000\n\n"
        while True:
            if await request.is_disconnected():
                break
            version = await run_in_threadpool(_read_version)
            if version != last:
                last = version
                idle = 0
                yield f"event: change\ndata: {version}\n\n"
            else:
                idle += 1
                if idle >= 15:
                    idle = 0
                    yield ": keep-alive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
