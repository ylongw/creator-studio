FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    REVIEW_HOST=0.0.0.0 \
    REVIEW_PORT=8765 \
    REVIEW_PROJECTS_ROOT=/review \
    REVIEW_CACHE_DIR=/state/cache \
    REVIEW_NOTES_ROOT=/state/notes \
    REVIEW_PROXY_ENABLED=false \
    REVIEW_FFPROBE_ENABLED=false \
    REVIEW_SCAN_TTL_S=30

WORKDIR /app

COPY review_server.py /app/review_server.py
COPY server /app/server
COPY static /app/static

RUN groupadd -g 1000 creator && useradd -u 1000 -g 1000 -m -s /usr/sbin/nologin creator \
    && mkdir -p /review /state/cache /state/notes \
    && chown -R 1000:1000 /app /state

USER 1000:1000

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)" || exit 1

ENTRYPOINT ["python3", "/app/review_server.py"]
