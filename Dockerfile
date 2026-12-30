# syntax=docker/dockerfile:1.7
# Multi-stage build: builder compiles wheels (including optional Rust core),
# runtime keeps only the installed environment.

FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Build toolchain only needed in the builder stage.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY outsearch ./outsearch
COPY rust ./rust

# Build a wheel for the package plus the optional Rust acceleration wheel when
# the crate is present; both are installed into the runtime image below.
RUN pip install --upgrade pip wheel \
    && pip wheel --no-deps -w /wheels . \
    && if [ -f rust/outsearch_core/Cargo.toml ] && command -v cargo >/dev/null 2>&1; then \
         pip install maturin && (cd rust/outsearch_core && maturin build --release -o /wheels); \
       fi


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OUTSEARCH_TRANSPORT=streamable-http \
    OUTSEARCH_HOST=0.0.0.0 \
    OUTSEARCH_PORT=8765 \
    OUTSEARCH_PRIVATE_DIR=/data/private \
    OUTSEARCH_CRAWL_STATE_DIR=/data/state \
    OUTSEARCH_CACHE_DB=/data/cache/pages.sqlite3

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 outsearch \
    && mkdir -p /data/private /data/state /data/cache \
    && chown -R outsearch:outsearch /data

WORKDIR /app

COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir "uvicorn>=0.30,<1" \
    && pip install --no-cache-dir /wheels/*.whl \
    && rm -rf /wheels

USER outsearch

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8765/health || exit 1

CMD ["outsearch", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8765"]
