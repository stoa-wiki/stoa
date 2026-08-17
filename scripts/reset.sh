#!/usr/bin/env bash
# stoa — local reset. Stops the dev servers and/or wipes ALL local data
# (Postgres volume + uploaded files), so you can retest from a clean slate.
# Local dev only.
#
# Usage:
#   ./scripts/reset.sh            # stop servers + wipe data (full reset)
#   ./scripts/reset.sh --data     # wipe data only (leave servers running)
#   ./scripts/reset.sh --servers  # stop servers only (keep data)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

MODE="${1:-all}"
case "$MODE" in
  all|--data|--servers) ;;
  *)
    echo "Unknown option: $MODE" >&2
    echo "Usage: ./scripts/reset.sh [--data | --servers]" >&2
    exit 2
    ;;
esac

stop_servers() {
  echo "==> Stopping dev servers (backend uvicorn + frontend vite)…"
  pkill -f "uvicorn stoa.asgi:app" 2>/dev/null || true
  pkill -f "vite" 2>/dev/null || true
}

wipe_data() {
  echo "==> Tearing down Postgres + deleting its volume (all brains/graph/pages gone)…"
  docker compose down -v
  echo "==> Deleting local uploaded files (filesystem storage providers)…"
  rm -rf backend/_stoa_storage ./_stoa_storage 2>/dev/null || true
}

case "$MODE" in
  --servers)
    stop_servers
    echo
    echo "Servers stopped. Local data left intact."
    ;;
  --data)
    wipe_data
    echo
    echo "Data wiped. Servers left running (they'll error until you re-run migrations)."
    echo "Re-seed with:  ( cd backend && uv run alembic upgrade head )"
    ;;
  all)
    stop_servers
    wipe_data
    echo
    echo "Reset complete. Everything is stopped and wiped. To start fresh:"
    echo "  ./scripts/dev.sh             # full stack"
    echo "  ./scripts/dev.sh --frontend  # UI only"
    ;;
esac
