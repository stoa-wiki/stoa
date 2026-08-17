#!/usr/bin/env bash
# Regenerate every connect artifact from the two sources of truth (the client registry + the MCP
# surface manifest). Run after ANY change to the MCP tool surface (backend) or the client registry /
# skill template (frontend).
set -euo pipefail
cd "$(dirname "$0")/.."
echo "→ exporting the MCP surface manifest from the live server…"
( cd backend && uv run stoa mcp --export-manifest ../docs/connect/mcp-surface.json )
echo "→ regenerating docs/connect/* from the registry + manifest…"
( cd frontend && npm run gen:connect )
echo "✓ connect artifacts regenerated. Commit any docs/connect changes."
