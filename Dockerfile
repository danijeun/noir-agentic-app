# syntax=docker/dockerfile:1

# --- Stage 1: build the React/assistant-ui SPA into web/dist -----------------
FROM node:22-slim AS web-build
WORKDIR /web
# Install deps against the lockfile first for cache-friendly rebuilds.
COPY web/package.json web/package-lock.json ./
RUN npm ci
# Build the static SPA. The FastAPI bridge serves the result from web/dist.
COPY web/ ./
RUN npm run build

# --- Stage 2: Python runtime that serves API + the built SPA -----------------
FROM python:3.11-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install the package and its runtime extras (web bridge + doc ingest).
# Dev/test deps are intentionally excluded from the shipped image; pass
# --build-arg INSTALL_EXTRAS="web,docs,dev" to build a test variant.
ARG INSTALL_EXTRAS="web,docs"
COPY pyproject.toml README.md ./
COPY noir_agentic_demo/ ./noir_agentic_demo/
RUN pip install -e ".[${INSTALL_EXTRAS}]"

# Built SPA from stage 1 — server mounts it at "/" from /app/web/dist.
COPY --from=web-build /web/dist ./web/dist

# Run as a non-root user; host-local stores are mounted as volumes at runtime.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/conversations_store /app/auth_store \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Bind 0.0.0.0 *inside the container only*. Publish as 127.0.0.1:8000:8000 on
# the host (see docker-compose.yml) to preserve the localhost-only design.
CMD ["uvicorn", "noir_agentic_demo.api.server:app", "--host", "0.0.0.0", "--port", "8000"]
