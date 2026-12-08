# syntax=docker/dockerfile:1

# Build stage: pycairo has no Linux wheels on PyPI, so uv compiles it here.
FROM docker.io/library/debian:trixie-slim AS build
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-dev gcc pkg-config libcairo2-dev \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/bin/python3 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

# Frontend stage: esbuild bundles the TypeScript into web/dist. Node stays out of the runtime image.
FROM docker.io/library/node:26-trixie-slim AS web
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund
COPY web/ ./web/
RUN npm run build

# Runtime stage: the finished venv plus the runtime libraries.
FROM docker.io/library/debian:trixie-slim
# poppler: page images and text positions; libcairo2: PDF rendering
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 libcairo2 poppler-utils \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd -g 10001 penlift-worker \
 && useradd --no-log-init -u 10001 -g 10001 penlift-worker \
 && install -d -m 0700 -o 10001 -g 10001 /cache /cache/jobs \
 && touch /cache/jobs/.keep
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY penlift ./
COPY src/ ./src/
COPY web/ ./web/
COPY --from=web /app/web/dist ./web/dist
ENV PATH=/app/.venv/bin:$PATH PENLIFT_DATA=/data PYTHONUNBUFFERED=1
EXPOSE 8765
# python as PID 1 ignores SIGTERM; SIGINT stops the server at once
STOPSIGNAL SIGINT
# set PENLIFT_PASSWORD to require a password (HTTP Basic auth)
CMD ["./penlift", "serve", "--host", "0.0.0.0", "--port", "8765", "--no-open"]
