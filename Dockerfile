# syntax=docker/dockerfile:1.7

FROM python:3.11-slim-bookworm AS python-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        curl \
        ghostscript \
        libgl1 \
        libglib2.0-0 \
        libgomp1 \
        tini \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12.1 /uv /uvx /bin/

WORKDIR /app

FROM python-base AS core-dependencies

COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

FROM core-dependencies AS ocr-dependencies

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra ocr --no-install-project

FROM core-dependencies AS python-runtime

COPY alembic.ini ./
COPY migrations ./migrations
COPY chemextract ./chemextract
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --no-cache

RUN groupadd --system --gid 10001 chemextract \
    && useradd --system --uid 10001 --gid chemextract --home-dir /app chemextract \
    && mkdir -p /app/data /app/.cache \
    && chown -R chemextract:chemextract /app/data /app/.cache

ENV XDG_CACHE_HOME=/app/.cache \
    PADDLE_PDX_CACHE_HOME=/app/.cache/paddlex

ENTRYPOINT ["/usr/bin/tini", "--"]

FROM python-runtime AS api
USER chemextract
EXPOSE 8000
CMD ["chemextract-api"]

FROM ocr-dependencies AS ocr-runtime

COPY alembic.ini ./
COPY migrations ./migrations
COPY chemextract ./chemextract
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra ocr --no-editable --no-cache

RUN groupadd --system --gid 10001 chemextract \
    && useradd --system --uid 10001 --gid chemextract --home-dir /app chemextract \
    && mkdir -p /app/data /app/.cache \
    && chown -R chemextract:chemextract /app/data /app/.cache

ENV XDG_CACHE_HOME=/app/.cache \
    PADDLE_PDX_CACHE_HOME=/app/.cache/paddlex

ENTRYPOINT ["/usr/bin/tini", "--"]

FROM ocr-runtime AS worker
USER chemextract
CMD ["chemextract-worker"]

FROM ocr-runtime AS mcp
USER chemextract
EXPOSE 8001
CMD ["chemextract-mcp"]
