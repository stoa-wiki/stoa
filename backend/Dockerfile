# syntax=docker/dockerfile:1

# ---- Stage 1: build the SPA ----
FROM node:22-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci
COPY frontend/ ./
RUN npm run build   # → /frontend/dist

# ---- Stage 2: python runtime ----
FROM python:3.13-slim

# Proactively apply Debian-stable SECURITY patches to the base OS packages. We install no apt
# packages of our own — everything under the OS layer (liblzma5, zlib, openssl, …) is inherited
# transitively from python:3.13-slim, and that floating tag only refreshes when the base image
# itself is rebuilt. That lag is exactly what produces the recurring "OS container updates
# required" findings (e.g. CVE-2026-34743 in liblzma5). Upgrading here means every image build
# pulls the latest security patches, so the image self-heals on each deploy rather than waiting
# for the base tag to catch up. Plain `upgrade` (NOT `dist-upgrade`) is deliberate: it bumps
# already-installed packages to their newest patch versions but never adds or removes a package
# to satisfy a changed dependency — so the package set (and thus the blast radius) is unchanged;
# app deps stay frozen via the uv/npm lockfiles below.
# Guarded by backend/tests/test_dockerfile_security.py; proven end-to-end by the deploy smoke test.
RUN apt-get update \
    && apt-get -y upgrade \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
WORKDIR /app

# Install deps first (layer cache) using the lockfile for reproducibility
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev

# App code
COPY backend/stoa ./stoa
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations

# Built SPA, served by FastAPI when STOA_STATIC_DIR points here
COPY --from=frontend /frontend/dist ./static
ENV STOA_STATIC_DIR=/app/static

# /app on the path so the `stoa` source is importable for every process — notably the
# `alembic` console script (sys.path[0] = its bin dir, not the CWD), whose env.py imports
# `stoa.config`. The editable install's finder maps nothing (uv sync ran before the source
# was copied), so rely on PYTHONPATH rather than the .pth.
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1
# ^ PYTHONUNBUFFERED: stdout/stderr are block-buffered when not a TTY (ECS awslogs), so a crash
# before flush loses ALL output — a boot failure would show "exit 1" with zero log streams
# (exactly what a missing-dep crash did on the first auth deploy). Unbuffered = crashes are logged.
EXPOSE 8000

# Resolve DB DSN → run migrations → exec uvicorn (see stoa/entrypoint.py)
CMD ["python", "-m", "stoa.entrypoint"]
