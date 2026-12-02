# 政大圖書館座位共享系統 — 單一容器部署（後端 API + 前端靜態檔）
# 注意：SQLite 版本請只跑 1 個 worker；資料庫掛載於 /app/backend/data。
FROM python:3.11-slim

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend backend
COPY frontend frontend

ENV DEMO_MODE=1 \
    AUTO_SEED=1 \
    SEAT_DB_PATH=/app/backend/data/seats.db
VOLUME ["/app/backend/data"]
EXPOSE 8000

WORKDIR /app/backend
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
