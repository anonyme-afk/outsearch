FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Minimal system deps for lxml / TLS roots.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY outsearch ./outsearch
RUN pip install --upgrade pip && pip install ".[server]"

# Optional headless browser for render_js=true (uncomment to enable):
# RUN pip install playwright && playwright install --with-deps chromium

RUN useradd --create-home --uid 10001 outsearch \
    && mkdir -p /data/private /data/state \
    && chown -R outsearch:outsearch /data /app
USER outsearch

ENV OUTSEARCH_TRANSPORT=streamable-http \
    OUTSEARCH_HOST=0.0.0.0 \
    OUTSEARCH_PORT=8765 \
    OUTSEARCH_PRIVATE_DIR=/data/private \
    OUTSEARCH_CRAWL_STATE_DIR=/data/state

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8765/health || exit 1

CMD ["outsearch", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8765"]
