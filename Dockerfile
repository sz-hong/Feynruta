# Feynruta Server
#   docker build -t feynruta-server .
#   docker run -p 8000:8000 -v feynruta-data:/data feynruta-server
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FEYNRUTA_DB_PATH=/data/feynruta.db \
    FEYNRUTA_PACKS_DIR=/app/content/packs

WORKDIR /app
COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt

COPY backend/ backend/
COPY shared/ shared/
COPY content/ content/

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data && chown app:app /data
USER app
VOLUME ["/data"]

EXPOSE 8000
# --ws-max-size：一則 WebSocket 訊息最大 64 KB（protocol MAX_FRAME_BYTES），太大的訊框在解析前就拒絕
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "65536"]
