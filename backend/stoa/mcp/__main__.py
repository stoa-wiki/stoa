"""stdio entrypoint: `stoa mcp` (or `python -m stoa.mcp`). Claude Desktop / local agents launch
this as a subprocess.

Builds its own Settings + session factory + providers exactly like the CLI (stoa/cli.py), then runs
the shared server object over stdio. Local machine-trust: no token (AUTH_MODE=none → the implicit
owner). When the user set NO provider (neither in the shell nor in `.env`) it AUTO-DETECTS the LLM
provider from the environment so they get a real provider when creds are present, or a loud
warning (not silent-garbage `fake` answers). An explicitly-configured provider (env or .env) is
always honored verbatim and silently."""
from __future__ import annotations

import os
import sys

from stoa.config import Settings
from stoa.db import make_session_factory
from stoa.mcp.server import build_mcp_server
from stoa.providers.detect import detect_llm_provider
from stoa.providers.document import get_converter
from stoa.providers.llm import get_llm
from stoa.providers.storage import get_storage


def main() -> None:
    # Resolve Settings FIRST — this honors both the shell environment AND a `.env` file (a
    # first-class stoa config surface, README §Configuration). `model_fields_set` tells us whether
    # the user actually set the provider (via env OR .env) vs. left it at the code default: it
    # contains "llm_provider" only when the user set it. Gate auto-detect on THAT, never on
    # os.environ alone — otherwise a `.env`-only STOA_LLM_PROVIDER would be clobbered by a forced
    # `fake` (an init kwarg is highest precedence in pydantic-settings) plus a bogus warning.
    settings = Settings()
    if "llm_provider" not in settings.model_fields_set:
        # No explicit choice anywhere → auto-detect from the environment and override the default.
        provider, reason = detect_llm_provider(os.environ)
        if provider == "fake":
            # Loud warning: we fell back to the non-functional test provider (no creds found). All
            # output goes to stderr; stdout is the MCP stdio JSON-RPC channel and must stay clean.
            print(f"stoa mcp: WARNING — {reason}", file=sys.stderr, flush=True)
        else:
            # A real provider was auto-detected — surface which, so the launch log isn't opaque.
            print(f"stoa mcp: {reason}", file=sys.stderr, flush=True)
        settings = Settings(llm_provider=provider)
    # Else: the user chose explicitly (env or .env) — honor it verbatim and stay silent.
    session_factory = make_session_factory(settings)
    providers = {
        "llm": get_llm(settings),
        "storage": get_storage(settings),
        "converter": get_converter(settings),
    }
    mcp = build_mcp_server(settings=settings, session_factory=session_factory, providers=providers)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
