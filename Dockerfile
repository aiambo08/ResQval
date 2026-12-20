# syntax=docker/dockerfile:1

# --- 1. Build de la sala (React + Vite) ---
FROM node:24-slim AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- 2. Backend (FastAPI) que sirve API + sala ---
FROM python:3.13-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/resqval ./resqval
RUN uv sync --frozen --no-dev

COPY --from=frontend /src/dist ./static

# Usuario sin privilegios. El contenedor arranca como root solo para dar /data (el volumen,
# que Railway monta como root) a este usuario; el entrypoint baja de privilegios con setpriv.
# Sin VOLUME: Railway lo rechaza; el volumen se adjunta al servicio en /data.
RUN useradd --create-home --uid 10001 resqval && mkdir -p /data && chown resqval /data
COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/resqval-entrypoint

ENV RESQVAL_HOST=0.0.0.0 \
    RESQVAL_STATIC_DIR=/app/static \
    RESQVAL_DB_PATH=/data/resqval.sqlite \
    RESQVAL_ENV=production
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz', timeout=2)"

ENTRYPOINT ["/usr/local/bin/resqval-entrypoint"]
CMD ["/app/.venv/bin/resqval"]
