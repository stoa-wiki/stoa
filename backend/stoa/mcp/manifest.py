"""Export a machine-readable snapshot of stoa's MCP tool surface (anti-drift bridge).

The connect-doc generator (frontend/scripts/gen-connect-docs.ts) consumes this so the skill's
TOOL-FACTS are derived from the code, never hand-copied — the moment a tool is renamed or a
description edited, the manifest changes and the mirror test (test_mcp_surface_manifest) fails
until it's regenerated. The hand-authored JUDGMENT (when-to-use, examples) stays in the generator's
template; only the mechanical facts come from here.

`build_surface_manifest` introspects a REAL built server with fake providers (no DB/LLM calls at
build time), so it always mirrors the actual registered tools. The ERROR_CATALOG is curated here
(the strings live across tools.py/brains.py/ingest_io.py behind errors.py's 'say what went wrong AND
what to do next' contract) — we pair each with the agent's next step for the skill's error section.
"""
from __future__ import annotations

from stoa.config import Settings
from stoa.providers.llm import FakeLLM

LEAN5_NAMES = [
    "stoa_ask", "stoa_list_brains", "stoa_lookup_entity",
    "stoa_ingest_document", "stoa_ingest_status",
]

# The curated error → next-step catalog ("errors are the next step"). Sourced from the real
# strings in brains.py / deps.py / tools.py / ingest_io.py; kept here so the skill's error section
# regenerates with the code. When you add/alter a user-facing MCP error, update this list.
ERROR_CATALOG = [
    {"error": "This token is read-only.",
     "next_step": "If the user connected with a token (PAT): mint a write-scoped token in stoa "
                  "Settings → Access tokens, replace it in the client's MCP config, then retry. If "
                  "they connected via OAuth (ChatGPT / Claude.ai): reconnect the connector and grant "
                  "WRITE access at the consent screen."},
    {"error": "You have read-only access to this brain.",
     "next_step": "The user's identity lacks write on this brain — they must grant write access to "
                  "themselves/the token owner, or pick a brain they own."},
    {"error": "Multiple brains available (…). Pass `brain` (a name or id).",
     "next_step": "Call stoa_list_brains, show the user the choices, then pass the chosen name/id."},
    {"error": "Brain '…' not found. Call stoa_list_brains to see yours.",
     "next_step": "Call stoa_list_brains and use an exact name or id from the result."},
    {"error": "No entity named '…' in this brain. Try stoa_ask, or check the exact name.",
     "next_step": "Fall back to stoa_ask for the same question, or confirm the entity's exact name."},
    {"error": "upload_required (a one-click link is returned instead of a job id)",
     "next_step": "Relay the returned message + link VERBATIM. Do NOT read/convert the file "
                  "yourself. This is success-in-progress, not a failure."},
]


def _param_type(spec: dict) -> str:
    """Best-effort human 'type' for a JSON-schema property. Optional MCP params surface as a union
    (e.g. `question: str | None`), which pydantic emits as `anyOf: [{type: X}, {type: null}]` with
    NO top-level `type` — so a naive spec.get('type') would report the wrong/empty type. Prefer a
    plain `type`; else pull the first non-null branch out of an `anyOf`/`oneOf`; else fall back to
    a list-form `type: [X, "null"]`. Returns 'string' only as a true last resort."""
    t = spec.get("type")
    if isinstance(t, str):
        return t
    if isinstance(t, list):  # JSON-schema list form: ["string", "null"]
        non_null = [x for x in t if x != "null"]
        if non_null:
            return non_null[0]
    for key in ("anyOf", "oneOf"):
        branches = spec.get(key)
        if isinstance(branches, list):
            for branch in branches:
                if isinstance(branch, dict) and branch.get("type") not in (None, "null"):
                    return branch["type"]
    return "string"


def _param_table(schema: dict) -> dict:
    """Flatten a tool's JSON-schema `parameters` into {name: {type, required, description}}."""
    props = (schema or {}).get("properties", {}) or {}
    required = set((schema or {}).get("required", []) or [])
    out: dict[str, dict] = {}
    for name, spec in props.items():
        spec = spec or {}
        out[name] = {
            "type": _param_type(spec),
            "required": name in required,
            "description": spec.get("description", ""),
        }
    return out


def build_surface_manifest() -> dict:
    """Introspect a built MCP server (fake providers) → the serializable surface manifest."""
    # Local import keeps this module import-light and avoids a cycle with server.py at module load.
    from stoa.mcp.server import build_mcp_server

    settings = Settings(llm_provider="fake")
    mcp = build_mcp_server(settings=settings, session_factory=None,
                           providers={"llm": FakeLLM(responses=[]), "storage": None,
                                      "converter": None})
    tools = []
    for t in mcp._tool_manager.list_tools():   # sync, dependency-free (verified for mcp>=1.28)
        ann = getattr(t, "annotations", None)
        # Default False = an un-annotated tool is treated as a WRITE (the safe over-claim: a client
        # sees it as mutating and asks for confirmation, rather than silently trusting it read-only).
        read_only = bool(getattr(ann, "readOnlyHint", False)) if ann else False
        tools.append({
            "name": t.name,
            "description": (t.description or "").strip(),
            "read_only": read_only,
            "params": _param_table(getattr(t, "parameters", {}) or {}),
        })
    tools.sort(key=lambda d: LEAN5_NAMES.index(d["name"]) if d["name"] in LEAN5_NAMES else 99)
    return {"tools": tools, "errors": ERROR_CATALOG}
