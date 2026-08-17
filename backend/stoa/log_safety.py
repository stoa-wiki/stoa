"""Tiny, dependency-free helper for making a user/agent-supplied string safe to embed in a stored
brain-timeline (Event) log summary. Lives at the top level so any layer can import it without an odd
peer-module dependency: the query log lives in `retrieval/pipeline.py` and the ingest log in
`ingest/pipeline.py`, and importing one sibling from the other would be a bad dependency direction —
this neutral home is importable by both (and has zero stoa-internal imports).
"""
from __future__ import annotations


def _safe_log_summary(text: str, *, limit: int = 120) -> str:
    """Strip control chars (CR/LF/NUL/TAB/etc) from a user-supplied log summary so it can't spoof
    extra log lines or inject a NUL Postgres rejects. The log renders as text (React-escaped on the
    frontend), so this is INTEGRITY / anti-spoof, NOT HTML-escaping (server-side escaping would
    double-escape the JSON the FE already escapes). Mirrors _safe_filename in api/routes/pages.py."""
    cleaned = "".join(c for c in (text or "") if c.isprintable() or c == " ")
    return cleaned[:limit]
