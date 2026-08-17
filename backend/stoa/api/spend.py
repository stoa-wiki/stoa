"""A SEPARATE, PRE-CALL spend-gate at the LLM dispatch chokepoint.

Why this is a distinct seam from the resolver and the usage meter
-----------------------------------------------------------------
Three things live at the model-call boundary, and they answer three different questions — the
LiteLLM-pattern research confirmed they must stay separate:

  1. the RESOLVER (deps.get_llm_dep / mcp llm_resolver) — "WHOSE credentials do we call under?"
  2. this SPEND-GATE — "are you ALLOWED to spend right now?" — asked BEFORE the model is called.
  3. the usage METER (eval.usage.record_usage) — "how much did that call cost?" — recorded AFTER.

The gate exists because a post-call meter can BILL but can never PREVENT: by the time the meter sees
tokens, the money is already spent. Only a pre-call check can stop a runaway loop before it becomes
the $18k-surprise-bill class of incident. So the gate fires at the dispatch chokepoint, before the
provider actually calls the model, and can reject by raising SpendExceeded.

CAP-SUBJECT-NEUTRAL (load-bearing design invariant)
---------------------------------------------------
The gate's context carries GENERIC attribution — identity, tenant, task, projected cost — and NOTHING
subject-specific (no "collaborator" field). That is deliberate: the SAME hook must serve BOTH
  • an OWNER capping a shared collaborator's spend on the owner's keys, and
  • a user capping their OWN inference.
Baking a "collaborator" concept into the engine would foreclose the second case; keeping it neutral
lets an optional deployment layer decide whose cap applies from the identity/tenant it recognizes.

Scope (what the ENGINE ships vs. what an optional deployment layer owns)
------------------------------------------------------------------------
The engine ships ONLY the pre-call CHECK POINT plus a byte-identical NO-OP default: with no gate
installed (the self-host path) check_spend does nothing and the call proceeds unchanged. The
real reserve→commit ledger — projecting cost, atomically reserving budget, committing the actual
spend from the post-call meter, refunding on failure — lives in an optional deployment layer, injected
via set_spend_gate. This module is just the point where "may I spend?" is asked.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass


class SpendExceeded(Exception):
    """Raised by an installed spend-gate to REJECT an LLM call before dispatch (a hard cap was hit).

    Deliberately NOT a ProviderError: it isn't a provider-call failure, so it must not be routed to
    the generic 502 provider handler NOR classified retryable on the ingest retry path (retrying a
    call the cap already denied would just burn attempts). It gets its own clean HTTP mapping (402
    Payment Required) in create_app. The message is user-facing and actionable."""


@dataclass(frozen=True)
class SpendContext:
    """The cap-subject-NEUTRAL context handed to the spend-gate at the pre-call chokepoint.

    Fields are generic attribution the engine can supply (or leave None) — never a hard-coded cap
    SUBJECT. On the self-host path everything but `task` is None (the engine knows only which task it
    is about to run); an optional deployment layer's per-tenant provider fills
    identity/tenant/projected_cost so its gate can decide whose cap applies (owner-caps-collaborator OR
    user-self-caps)."""
    identity_id: uuid.UUID | None
    tenant_id: uuid.UUID | None
    task: str
    projected_cost: float | None = None


# Process-global spend-gate. Default None = today's behavior: check_spend is a no-op,
# so the engine's dispatch path is BYTE-IDENTICAL with no gate installed. Not a ContextVar: a
# cap spans the whole request (and the raw ingest thread, where contextvars reset), and there is
# exactly one installed gate — a module global is the right scope. Mirrors eval.usage._sink.
_spend_gate: "Callable[[SpendContext], None] | None" = None


def set_spend_gate(fn: "Callable[[SpendContext], None] | None") -> None:
    """Install (or clear, with None) the pre-call spend-gate. An optional deployment layer can install
    a gate that reserves budget / enforces a hard cap and RAISES SpendExceeded to reject; the default
    None keeps the engine's no-gate behavior unchanged (byte-identical)."""
    global _spend_gate
    _spend_gate = fn


def check_spend(ctx: SpendContext) -> None:
    """The PRE-call chokepoint: ask the installed gate "may this call spend?" BEFORE dispatch.

    No gate installed (self-host) → no-op, the call proceeds unchanged. An installed gate
    either returns (allowed) or raises SpendExceeded (rejected) to PREVENT the call. Any other
    exception the gate raises propagates unchanged (a gate bug must be loud, not swallowed —
    fail-closed on the money path; a broken gate should not silently permit unbounded spend)."""
    gate = _spend_gate
    if gate is not None:
        gate(ctx)  # returns => allowed; raises SpendExceeded => rejected (pre-dispatch)
