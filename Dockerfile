# 政大圖書館座位共享系統 — 單一容器部署（後端 API + 前端靜態檔）
# 注意：SQLite 版本請只跑 1 個 worker；資料庫掛載於 /app/backend/data。
#
# 預設為「正式模式」（DEMO_MODE=0）：測試帳號、密碼登入、時間快轉、重建資料都關閉。
# 課堂展示請明確加上 -e DEMO_MODE=1。
# 放在反向代理（Nginx）後面時，代理連進容器的來源是 Docker 閘道 IP，需設定 FORWARDED_ALLOW_IPS
# 才會採用代理傳來的使用者 IP（否則所有人共用同一組限流額度）。用法見 README「部署 → Docker」。
FROM python:3.11-slim

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend backend
COPY frontend frontend

ENV DEMO_MODE=0 \
    AUTO_SEED=1 \
    SEAT_DB_PATH=/app/backend/data/seats.db
VOLUME ["/app/backend/data"]
EXPOSE 8000

WORKDIR /app/backend
# --proxy-headers 為 uvicorn 預設值，這裡明寫出來；信任哪些代理由 FORWARDED_ALLOW_IPS 決定（預設只信任 127.0.0.1）
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
