#!/usr/bin/env bash
# stoa — start the local stack for development / a visual pass.
#
#   ./scripts/dev.sh              # full stack: Postgres + migrations + backend API + frontend
#   ./scripts/dev.sh --frontend   # frontend only (no Docker/backend) — fastest way to eyeball the UI
#
# Env you may want to set first (for real LLM answers in full-stack mode):
export STOA_LLM_PROVIDER=bedrock
export AWS_PROFILE=default
export STOA_AWS_REGION=us-west-2
# Without those, it uses the deterministic fake LLM (ingest needs a real LLM to extract).
#
# Set NO_OPEN=1 to skip auto-opening the browser.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

FRONTEND_URL="http://localhost:5173"
API_URL="http://localhost:8000"

# Poll an HTTP URL until it responds, or give up after ~30s. Non-fatal.
wait_for_url() {
  local url="$1" name="$2"
  for _ in $(seq 1 30); do
    if curl -sf "$url" >/dev/null 2>&1; then
      echo "    $name: ready"
      return 0
    fi
    sleep 1
  done
  echo "    $name: not responding yet (check logs)"
  return 1
}

# Open a URL in the default browser unless NO_OPEN is set. Best-effort, never fatal.
open_browser() {
  [ "${NO_OPEN:-0}" = "1" ] && return 0
  if command -v open >/dev/null 2>&1; then
    open "$1" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$1" >/dev/null 2>&1 || true
  fi
}

# Install frontend deps if they're missing (e.g. fresh checkout).
ensure_frontend_deps() {
  if [ ! -d frontend/node_modules ]; then
    echo "==> Installing frontend dependencies…"
    ( cd frontend && npm install )
  fi
}

# ---- Frontend-only mode: fastest path for a UI visual pass ------------------
if [ "${1:-}" = "--frontend" ] || [ "${1:-}" = "-f" ]; then
  ensure_frontend_deps
  echo "==> Starting frontend on :5173 (Ctrl+C to stop)…"
  echo "    Frontend: $FRONTEND_URL"
  # Open the browser once Vite is serving, then hand the terminal to Vite so
  # Ctrl+C stops it cleanly.
  ( wait_for_url "$FRONTEND_URL" "frontend" >/dev/null 2>&1 && open_browser "$FRONTEND_URL" ) &
  cd frontend
  exec npm run dev
fi

# ---- Full stack -------------------------------------------------------------
export STOA_DATABASE_URL="${STOA_DATABASE_URL:-postgresql+psycopg://stoa:stoa@localhost:5432/stoa}"

echo "==> Starting Postgres + pgvector…"
docker compose up -d db

echo "==> Waiting for Postgres to be healthy…"
cid="$(docker compose ps -q db)"
for _ in $(seq 1 30); do
  hs="$(docker inspect --format '{{.State.Health.Status}}' "$cid" 2>/dev/null || echo starting)"
  [ "$hs" = "healthy" ] && break
  sleep 2
done
echo "    db: ${hs:-unknown}"

echo "==> Applying migrations…"
( cd backend && uv run alembic upgrade head )

echo "==> Starting backend API on :8000 (logs: /tmp/stoa_backend.log)…"
( cd backend && nohup uv run uvicorn stoa.asgi:app --port 8000 > /tmp/stoa_backend.log 2>&1 & )

ensure_frontend_deps
echo "==> Starting frontend on :5173 (logs: /tmp/stoa_frontend.log)…"
( cd frontend && nohup npm run dev > /tmp/stoa_frontend.log 2>&1 & )

echo "==> Waiting for servers to come up…"
wait_for_url "$API_URL/docs" "API" || true
wait_for_url "$FRONTEND_URL" "frontend" || true

open_browser "$FRONTEND_URL"

echo
echo "Stack up:"
echo "  • API:      $API_URL  (docs at /docs)"
echo "  • Frontend: $FRONTEND_URL"
echo "  • LLM provider: ${STOA_LLM_PROVIDER:-fake}"
echo
echo "These servers run in the background. Stop them with:"
echo "  pkill -f 'uvicorn stoa.asgi:app'; pkill -f vite"
echo "Stop + wipe all local data:  ./scripts/reset.sh"
