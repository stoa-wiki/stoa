"""Mirror guard: the committed docs/connect/mcp-surface.json MUST equal a fresh export of the live
tool surface. Any change to the MCP tools (rename, new tool, edited description, changed
required-ness) fails HERE until you regenerate with `stoa mcp --export-manifest`. This is the
test_stages.py contract-mirror pattern, generalized to the whole tool surface — it's what keeps the
connector packs/skill self-maintaining as stoa evolves."""
from __future__ import annotations

import json
from pathlib import Path

from stoa.mcp.manifest import build_surface_manifest

# repo-root/docs/connect/mcp-surface.json — this test file is backend/tests/, so up two, then docs/.
_MANIFEST = Path(__file__).resolve().parents[2] / "docs" / "connect" / "mcp-surface.json"


def test_committed_manifest_matches_live_surface():
    assert _MANIFEST.exists(), (
        "docs/connect/mcp-surface.json is missing — regenerate with "
        "`cd backend && uv run stoa mcp --export-manifest ../docs/connect/mcp-surface.json`")
    committed = json.loads(_MANIFEST.read_text())
    live = build_surface_manifest()
    assert committed == live, (
        "The MCP tool surface changed but docs/connect/mcp-surface.json is stale. Regenerate:\n"
        "  cd backend && uv run stoa mcp --export-manifest ../docs/connect/mcp-surface.json\n"
        "then re-run the connect-doc generator (npm run gen:connect) so the skill/docs update too.")
