"""FastAPI 進入點。

啟動：cd backend && python -m uvicorn app.main:app --reload
前端（frontend/）由同一個服務提供，開啟 http://127.0.0.1:8000 即可。
"""
import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, group_services, seed, services
from .errors import ApiError
from .routers import admin, auth, dev, events, groups, libraries, me, reports, sessions, staff

logger = logging.getLogger("seats")


def sweep_once() -> dict:
    conn = db.connect()
    try:
        return services.run_sweep(conn)
    finally:
        conn.close()


def group_sweep_once() -> dict:
    """討論室揪團排程：截止未成團、截止前提醒、活動前提醒。"""
    conn = db.connect()
    try:
        return group_services.run_group_sweep(conn)
    finally:
        conn.close()


async def scheduler_loop():
    """後端排程：不依賴任何使用者開啟網頁，定期標記暫離超時的座位（可檢舉）並通知使用者，以及處理揪團。"""
    while True:
        try:
            result = await run_in_threadpool(sweep_once)
            if result["overdue_marked"]:
                logger.info("sweep: %s", result)
            g_result = await run_in_threadpool(group_sweep_once)
            if any(g_result.values()):
                logger.info("group sweep: %s", g_result)
        except Exception:  # noqa: BLE001 - 排程不可因單次錯誤停止
            logger.exception("sweep failed")
        await asyncio.sleep(config.SWEEP_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    if config.DEMO_MODE:
        logger.warning("DEMO_MODE=1：測試帳號登入、密碼登入、時間快轉與重建資料已開啟。正式上線請設定 DEMO_MODE=0。")
    if config.AUTO_SEED:
        conn = db.connect()
        try:
            empty = db.is_empty(conn)
        finally:
            conn.close()
        if empty:
            logger.warning("資料庫為空，自動建立示範資料：%s", seed.seed())
        else:
            # 既有資料庫（升級前建立）：只補上討論室示範資料，不動座位資料
            added = seed.seed_discussion_if_empty()
            if added:
                logger.warning("補建討論室揪團示範資料：%s", added)
    task = asyncio.create_task(scheduler_loop()) if config.ENABLE_SCHEDULER else None
    yield
    if task:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="政大圖書館座位共享與反佔位系統 API", version="1.0.0", lifespan=lifespan)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse(status_code=exc.status, content=exc.to_dict())


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    details = [{"loc": list(e.get("loc", [])), "msg": str(e.get("msg"))} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"error": {
        "code": "VALIDATION_ERROR", "message": "輸入資料格式錯誤", "details": details}})


@app.exception_handler(OverflowError)
async def overflow_error_handler(request: Request, exc: OverflowError):
    """網址或參數中的整數超過 SQLite INTEGER（64 位元）範圍時，sqlite3 會拋出 OverflowError。
    這是使用者輸入錯誤，回傳統一格式的 422；其他來源的 OverflowError 仍視為伺服器錯誤並記錄。"""
    if "SQLite INTEGER" in str(exc):
        return JSONResponse(status_code=422, content={"error": {
            "code": "VALIDATION_ERROR", "message": "輸入的數字超出允許範圍"}})
    logger.exception("unexpected OverflowError", exc_info=exc)
    return JSONResponse(status_code=500, content={"error": {
        "code": "INTERNAL_ERROR", "message": "伺服器發生錯誤，請稍後再試"}})


@app.middleware("http")
async def no_cache_static(request: Request, call_next):
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    else:
        response.headers.setdefault("Cache-Control", "no-store")
    return response


for r in (auth.router, libraries.router, sessions.router, reports.router, me.router, admin.router,
          events.router, dev.router, groups.router, staff.router):
    app.include_router(r)


@app.get("/api/health", tags=["system"])
def health():
    return {"ok": True, "demo_mode": config.DEMO_MODE}


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def api_not_found(path: str):
    raise ApiError(404, "NOT_FOUND", "找不到此 API")


app.mount("/", StaticFiles(directory=config.FRONTEND_DIR, html=True), name="frontend")
