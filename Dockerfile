# ── Stage 1: build the War Room SPA ─────────────────────────────────────────
# Base images come from AWS's public mirror of the official Docker library: on 2026-12-16 Docker Hub
# answered GitHub runners' anonymous pulls with 401 and blocked every deploy.
FROM public.ecr.aws/docker/library/node:20-slim AS frontend-build
WORKDIR /app/market_sentiment_tool
COPY market_sentiment_tool/package.json market_sentiment_tool/package-lock.json ./
RUN npm ci
COPY market_sentiment_tool/ ./
# Public by design (browser-side Supabase URL + publishable key). Same-origin API.
ARG VITE_SUPABASE_URL=""
ARG VITE_SUPABASE_PUBLISHABLE_KEY=""
ENV VITE_SUPABASE_URL=$VITE_SUPABASE_URL \
    VITE_SUPABASE_PUBLISHABLE_KEY=$VITE_SUPABASE_PUBLISHABLE_KEY \
    VITE_API_BASE_URL=""
RUN npm run build

# ── Stage 2: Python runtime (API + scheduled jobs share this image) ────────
FROM public.ecr.aws/docker/library/python:3.12-slim
WORKDIR /app
# git: the TradingAgents setup (tradehub/agents/setup_agents) clones its
# framework inside the running container; without git in the image that
# setup dies on every rebuild and has to be redone by hand (2026-11-02).
RUN apt-get update && apt-get install -y --no-install-recommends git curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# opencode CLI (pinned v1.19.5): the guidance extractor's second provider
# pool -- its gateway free models are the failover when the direct OpenRouter
# free route saturates (spec docs/superpowers/specs/2026-11-09-guidance-provider-cycling.md).
RUN curl -fsSL https://github.com/anomalyco/opencode/releases/download/v1.19.5/opencode-linux-x64.tar.gz \
    | tar -xz -C /usr/local/bin opencode \
    && opencode --version
ENV OPENCODE_DISABLE_AUTOUPDATE=1
RUN pip install --no-cache-dir uv
COPY pyproject.toml ./
RUN uv pip install --system --no-cache -r pyproject.toml
COPY tradehub/ ./tradehub/
COPY shared/ ./shared/
COPY market_sentiment_tool/backend/ ./market_sentiment_tool/backend/
COPY --from=frontend-build /app/market_sentiment_tool/dist ./market_sentiment_tool/dist
# MALLOC_ARENA_MAX: glibc otherwise keeps freed memory in up to 8 arenas per core,
# and the threaded API shares one small memory limit with every job (OOM 2026-12-03).
ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    MALLOC_ARENA_MAX=2
EXPOSE 8000
CMD ["sh", "-c", "uvicorn tradehub.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
