FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# requirements.txt 先 copy，讓 pip install 層可被 Docker cache
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 建立 non-root user
RUN useradd -m -u 1000 botuser

# 複製應用程式碼並授予權限
COPY src/ ./src/
RUN mkdir -p /app/logs && chown -R botuser:botuser /app

USER botuser

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import src.config; print('ok')"

CMD ["python", "-m", "src.main"]
