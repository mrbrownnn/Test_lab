# One Dockerfile, two images, selected by --target.
#
#   docker build --target gateway -t coach-gateway .
#   docker build --target worker  -t coach-worker  .
#
# Shared because gateway and worker share the same domain core and the same
# dependency tree. Two files would be two chances for them to drift, and a worker
# running a different core version than the gateway that queued the work is a
# very confusing afternoon.

# ─────────────────────────────────────────────────────────────────────────
# Builder: compile wheels here so the runtime image carries none of the tooling.
# ─────────────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

# build-essential is needed to compile a few wheels and must NOT survive into
# the runtime image — a compiler in production is a tool for whoever gets in.
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /build
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Dependency manifests FIRST, source second. Editing a line of Python must not
# reinstall the dependency tree — this ordering is the difference between a
# 10-second rebuild and a 4-minute one, every push.
COPY packages/coach_core/pyproject.toml packages/coach_core/
COPY packages/coach_platform/pyproject.toml packages/coach_platform/
COPY services/gateway/pyproject.toml services/gateway/
COPY services/worker/pyproject.toml services/worker/
COPY constraints.txt ./

COPY packages/coach_core/coach_core packages/coach_core/coach_core
COPY packages/coach_platform/coach_platform packages/coach_platform/coach_platform
COPY services/gateway/gateway services/gateway/gateway
COPY services/worker/worker services/worker/worker

RUN pip install -c constraints.txt \
      ./packages/coach_core \
      ./packages/coach_platform \
      ./services/gateway \
      ./services/worker

# ─────────────────────────────────────────────────────────────────────────
# Runtime base
# ─────────────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime-base

# PYTHONUNBUFFERED is not optional here. Without it the JSON log lines sit in a
# buffer, and a container that crashes produces empty `docker logs` — exactly
# when the logs are the only thing you have.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    PORT=8000

# Non-root, with a fixed high uid so the number is stable across rebuilds and
# can be referenced by a Kubernetes securityContext or a volume's ownership.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin appuser

COPY --from=builder /opt/venv /opt/venv

USER 10001
WORKDIR /home/appuser
EXPOSE 8000

# NO ARG, NO ENV, NO COPY for secrets. A key baked into a layer is permanent —
# deleting it in a later layer still leaves it recoverable with `docker history`.
# Secrets arrive at RUN time, from Secret Manager.

# ─────────────────────────────────────────────────────────────────────────
# Migrations. Deliberately NOT part of the serving images: a container that can
# rewrite the schema should not also be the one accepting public traffic.
#
# Placed before gateway/worker so the final stage — and therefore the default
# target of a `docker build` with no --target — stays `worker` rather than
# silently becoming this one.
# ─────────────────────────────────────────────────────────────────────────
FROM runtime-base AS migrate

USER root
# alembic is already a coach_platform dependency, but its env.py rewrites the URL
# to postgresql+psycopg: migrations are synchronous, and asyncpg — the only
# driver the serving images need — cannot run them.
RUN pip install --no-cache-dir "psycopg[binary]>=3.1"
COPY migrations /migrations
USER 10001

WORKDIR /migrations
CMD ["alembic", "upgrade", "head"]

# ─────────────────────────────────────────────────────────────────────────
# Gateway
# ─────────────────────────────────────────────────────────────────────────
FROM runtime-base AS gateway

# curl and wget are not in python:3.11-slim. A HEALTHCHECK using either makes
# the container permanently unhealthy and says nothing about why. Python is
# already here.
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import os,sys,urllib.request; \
sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",8000)}/healthz', timeout=2).status==200 else 1)"

# exec form via sh -c so $PORT expands, with `exec` so uvicorn REPLACES the
# shell and becomes PID 1. Without `exec`, uvicorn is a child of sh, SIGTERM
# stops at sh, and every bit of graceful-shutdown work in this repo is dead code.
CMD ["sh", "-c", "exec uvicorn gateway.main:app --host 0.0.0.0 --port ${PORT} --no-server-header --timeout-graceful-shutdown 15"]

# ─────────────────────────────────────────────────────────────────────────
# Worker
# ─────────────────────────────────────────────────────────────────────────
FROM runtime-base AS worker

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import os,sys,urllib.request; \
sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",8000)}/healthz', timeout=2).status==200 else 1)"

# The worker's graceful-shutdown window is much longer than the gateway's,
# because the thing it is draining genuinely takes a couple of minutes. This
# value must exceed WORKER_DRAIN_TIMEOUT_S, or uvicorn kills the drain the
# application is still performing.
CMD ["sh", "-c", "exec uvicorn worker.main:app --host 0.0.0.0 --port ${PORT} --no-server-header --timeout-graceful-shutdown 180"]
