"""The engine's DEFAULT LOCAL usage sink.

So a self-hoster records token usage into the SAME `usage_events` table the managed edition does — ONE
metering foundation, so a free→paid upgrade changes nothing about how usage/cost are computed. The engine
calls `stoa.eval.usage.record_usage(rec)` after every billable LLM call; when a sink is installed,
`record_usage` routes to it FAIL-OPEN (a throwing sink is caught + logged, never breaks the answer).

The LOCAL sink vs the managed sink:
  * The managed edition installs its own tenant-attributed sink first, writing each row under the armed
    tenant scope and dropping a tenant-less row (never a tenant-less billing row in a pooled
    multi-tenant DB).
  * LOCAL (this module) writes `tenant_id=None` directly and NEVER drops it — a None-tenant row IS the
    open-source usage (single-TENANT, app-layer, no row-level security). It is installed by `create_app`
    GUARDED on `get_sink() is None`, so an already-installed sink always wins.

WHY ITS OWN SHORT-LIVED SESSION: the sink fires at the LLM-dispatch chokepoint, reached on the request
thread AND on retrieval partition threads (rerank/query-embed) whose session is mid-transaction. Writing
on that live session would entangle a billing write with the read transaction (and be thread-unsafe from
the wrong place). So it opens its OWN session from the injected factory, commits, closes.

FAIL-OPEN everywhere: any error (no factory, DB down) is swallowed + logged — the meter must NEVER break
the user's answer (the engine also wraps the call, so this is belt-and-suspenders).
"""
from __future__ import annotations

import logging

from stoa.eval.usage import UsageRecord, get_sink, set_usage_sink
from stoa.usage_models import UsageEvent, units_for

log = logging.getLogger("stoa.usage_sink")


def make_local_usage_sink(session_factory):
    """Build the `(UsageRecord) -> None` LOCAL sink. Closes over `session_factory` (opens its OWN
    short-lived write session per record — see the module docstring). Writes `tenant_id=rec.tenant_id`
    (None in OSS) and NEVER drops a None-tenant row (that IS the OSS usage). FAIL-OPEN: never raises."""

    def _sink(rec: UsageRecord) -> None:
        try:
            with session_factory() as s:
                s.add(UsageEvent(
                    tenant_id=rec.tenant_id,       # None in OSS (inert) — kept, never dropped
                    brain_id=rec.brain_id,
                    identity_id=rec.identity_id,
                    task=rec.task,
                    input_tokens=int(rec.input_tokens or 0),
                    output_tokens=int(rec.output_tokens or 0),
                    model_id=rec.model_id,
                    units=units_for(rec),
                ))
                s.commit()
        except Exception:  # noqa: BLE001 — the meter must never break the metered call (fail-open)
            log.warning("local usage sink: failed to record a usage_events row (task=%s); dropped",
                        getattr(rec, "task", "?"), exc_info=True)

    return _sink


def install_default_usage_sink(session_factory) -> None:
    """Install the engine's default LOCAL usage sink — GUARDED so it never clobbers an already-installed
    sink. Called by `create_app`. Two guards, both load-bearing:
      * `get_sink() is None` — managed installs its tenant-attributed sink BEFORE create_app runs, so
        this must be a NO-OP when a sink already exists (managed's sink always wins, regardless of order).
      * `session_factory is not None` — with no DB factory there is nothing to record into; stay inert
        rather than install a sink that would only fail-open on every call."""
    if session_factory is None:
        return
    if get_sink() is None:
        set_usage_sink(make_local_usage_sink(session_factory))
