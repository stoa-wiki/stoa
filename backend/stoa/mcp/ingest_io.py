"""Topology detection + the byte-delivery seam for stoa_ingest_document.

MCP has no protocol primitive for a client to push a file's bytes to a server, so HOW bytes reach the
pipeline depends on WHERE the server runs relative to the file (its "topology"):
  - local (stdio): the server is on the same machine as the file → read it off disk.
  - remote (HTTP): the file is on the caller's machine, unreachable → return an out-of-band upload
    instruction (the agent/user uploads via the existing authenticated route). Bytes never go through
    the model in either case.

This module isolates that fork behind resolve_local_file/build_upload_instruction so that when MCP's
file-transfer spec (SEP-2631 files/authorizeUpload) lands, only the remote branch here changes — the
tool signature and the downstream ingest pipeline are untouched.
"""
from __future__ import annotations

from typing import Literal

Topology = Literal["local", "remote"]


def current_topology() -> Topology:
    """"remote" iff this tool call arrived over the streamable-HTTP transport (the SDK's low-level
    request context carries a Starlette Request); "local" for stdio (no HTTP request in context).

    This is the SECURITY GATE for the local file read: local-path reads happen ONLY under stdio
    same-machine trust; on HTTP a `path` must never cause the server to read its OWN disk."""
    try:
        from mcp.server.lowlevel.server import request_ctx
        ctx = request_ctx.get()
    except (LookupError, ImportError):
        return "local"
    return "remote" if getattr(ctx, "request", None) is not None else "local"


def build_upload_instruction(*, public_origin: str, brain_id: str, brain_name: str, path: str):
    """Build the adaptive remote-upload response for stoa_ingest_document(path=...) over HTTP.

    CREDENTIAL-FREE by design (re-evaluated 2026-07-10, from the live Amazon Quick test). The message
    leads with a **one-click magic link** — a deep-link to the pre-targeted upload screen, an
    ALREADY-authenticated page (the user's normal browser session), carrying NO token — and offers
    **attach-to-chat** as the fallback. It deliberately does NOT instruct the agent to POST with a
    bearer token: putting the PAT into an agent-run command sprawls the secret into the agent's
    transcript/logs (especially on hosted clients like Amazon Quick), and the model often doesn't even
    hold the token (it lives in the client's transport config, not the model's context). Script/CI
    authors who already hold a PAT in an env var can POST directly to `upload_url` (documented in the
    README/docs), so we keep `upload_url` as a plain, tokenless structured field — but never surface
    it as an in-chat action.

    `message` INTERPOLATES the untrusted `path`/`brain_name` (filename + brain name), so it MUST pass
    the MCP output-boundary sanitizer — the same invariant the tool bodies enforce on every returned
    free-text field (a poisoned filename/brain name could otherwise smuggle an exfil/spoof payload out
    to the client). We sanitize `message` at this single build point and NOT the `upload_url`/
    `magic_link` fields — those are server-constructed and must stay byte-exact for the client to
    open/POST. Import the sanitizer inside the function to avoid an import cycle (tools ↔ ingest_io)."""
    from stoa.mcp.tools import IngestUploadInstruction
    from stoa.mcp.sanitize import sanitize_text
    from pathlib import PurePosixPath, PureWindowsPath

    origin = (public_origin or "").rstrip("/")
    name = PureWindowsPath(path).name or PurePosixPath(path).name or "your file"
    upload_url = f"{origin}/api/brains/{brain_id}/sources"   # tokenless; for docs/scripts, not the chat
    magic_link = f"{origin}/brains/{brain_id}/ingest"
    message = sanitize_text(
        f"I can't read files on your computer from here (this stoa is remote), so I can't ingest "
        f"\"{name}\" into \"{brain_name}\" directly. The simplest way to finish:\n"
        f"1. Click to upload it in your browser (you're already signed in — no token needed): "
        f"{magic_link}\n"
        f"2. Or attach the file to this chat and ask me again, and I'll add its text.\n"
        f"Please DON'T read or convert the file yourself — uploading it (option 1) lets stoa process "
        f"the original with full fidelity."
    )
    return IngestUploadInstruction(brain=brain_name, message=message,
                                   upload_url=upload_url, magic_link=magic_link)


def resolve_local_file(path: str, *, max_mb: int) -> tuple[bytes, str]:
    """Read a local file's bytes for stoa_ingest_document(path=...) under stdio machine-trust.

    OS permissions are the fence (matches the reference MCP filesystem server): stoa reads what the
    OS user can read — no stoa-imposed allow-list. Guards convert the predictable failure modes into
    actionable MCPToolErrors (never a raw traceback, never a partial ingest). Returns (bytes, name).
    """
    from pathlib import Path
    from stoa.mcp.errors import MCPToolError

    try:
        p = Path(path).expanduser()
    except RuntimeError:
        # expanduser() raises RuntimeError for a "~user/…" whose home can't be resolved. Surface it as
        # an actionable error, not a bare traceback (the "no raw exception at a boundary" rule).
        raise MCPToolError(f"Could not resolve the path '{path}' — check it and try again.")
    if not p.exists():
        raise MCPToolError(f"There is no file at '{path}' — check the path and try again.")
    if p.is_dir():
        raise MCPToolError(f"'{path}' is a directory, not a file. Point me at a single file.")
    if not p.is_file():
        raise MCPToolError(f"'{path}' is not a regular file (a device/socket/FIFO can't be ingested).")
    try:
        size = p.stat().st_size
    except OSError as e:
        raise MCPToolError(f"Could not read '{path}': {e.strerror or e}.")
    if size == 0:
        raise MCPToolError(f"'{path}' is empty — nothing to ingest.")
    if size > max_mb * 1024 * 1024:
        raise MCPToolError(
            f"'{path}' is too large: {size // (1024*1024)}MB, over the {max_mb}MB limit for direct "
            f"ingest. Split it or raise STOA_MCP_MAX_FILE_MB.")
    try:
        raw = p.read_bytes()
    except PermissionError:
        raise MCPToolError(f"Permission denied reading '{path}'.")
    except OSError as e:
        raise MCPToolError(f"Could not read '{path}': {e.strerror or e}.")
    return raw, p.name
