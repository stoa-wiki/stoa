"""The inert PRE-INGEST gate seam, mirroring stoa.api.spend.

The default is NO gate (self-host byte-identical): with nothing installed, check_ingest does nothing and
ingest proceeds unchanged. An external deployment layer can install a gate that raises IngestBlocked to
refuse NEW ingest when a limit is reached (e.g. a storage ceiling). This exists because the MCP ingest
tool writes bytes DIRECTLY (storage.put + a job) rather than through the HTTP upload route, so any
HTTP-level ingest guard cannot see it — the gate is checked at the byte-known point BEFORE the write, and
is available to any future ingest entrypoint too.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


class IngestBlocked(Exception):
    """An installed ingest gate refused this NEW ingest (e.g. a storage limit reached). The caller maps
    it to a clean surface refusal (an MCP tool error / an HTTP 402), never a raw 500."""


@dataclass(frozen=True)
class IngestGateContext:
    """What a gate needs to decide: which brain, and how many bytes are about to be ingested."""
    brain_id: object       # a uuid.UUID at the call site
    incoming_bytes: int


# Process-global pre-ingest gate. Default None = today's behavior: check_ingest is a no-op, so the
# engine's ingest path is BYTE-IDENTICAL with no gate installed. Mirrors stoa.api.spend._spend_gate.
_ingest_gate: "Callable[[IngestGateContext], None] | None" = None


def set_ingest_gate(fn: "Callable[[IngestGateContext], None] | None") -> None:
    """Install (or clear, with None) the process-global pre-ingest gate: `(IngestGateContext) -> None`,
    raising IngestBlocked to refuse. The default None keeps the engine's no-gate behavior (byte-identical)."""
    global _ingest_gate
    _ingest_gate = fn


def get_ingest_gate() -> "Callable[[IngestGateContext], None] | None":
    """The installed pre-ingest gate, or None (default: no gate)."""
    return _ingest_gate


def check_ingest(ctx: IngestGateContext) -> None:
    """Ask the installed gate 'may this ingest proceed?'. No gate installed -> allow (no-op). An installed
    gate either returns (allowed) or raises IngestBlocked (rejected) to PREVENT the ingest before any bytes
    are written."""
    gate = _ingest_gate
    if gate is not None:
        gate(ctx)
