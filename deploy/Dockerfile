FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY web ./web
COPY migrations ./migrations
COPY alembic.ini ./
COPY deploy/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN pip install -e . \
    && chmod +x /usr/local/bin/docker-entrypoint.sh \
    && useradd --create-home --shell /bin/bash app \
    && mkdir -p /data \
    && chown -R app:app /app /data

USER app

ENV APP_HOST=0.0.0.0 \
    APP_PORT=8010 \
    CHECKPOINT_DB_PATH=/data/checkpoints.sqlite \
    AUTH_ENABLED=true \
    AUTH_USERNAME=traveler \
    LLM_PROVIDER=ollama \
    LLM_BASE_URL=http://host.docker.internal:11434 \
    LLM_MODEL=qwen3:8b

VOLUME ["/data"]
EXPOSE 8010

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health', timeout=2)"

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "travel_agent.api.app:app", "--host", "0.0.0.0", "--port", "8010"]
