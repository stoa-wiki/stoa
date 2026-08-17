"""A fail-open usage meter for the eval harness: capture per-call token usage at the provider
boundary and aggregate it per document / per query. Inactive by default — the hot chat
path pays nothing; the eval harness activates a capture around ingest/query.

Design: a contextvar holds the active meter (None when inactive). The provider calls
record_usage() after each LLM call; when no meter is active it's a no-op. Never raises — a
missing/garbage usage payload records nothing rather than breaking ingest/eval."""
from __future__ import annotations

import contextlib
import contextvars
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

_active: contextvars.ContextVar["UsageMeter | None"] = contextvars.ContextVar(
    "stoa_usage_meter", default=None)

# An ALWAYS-ON, process-wide usage sink. Independent of the eval `_active` meter:
# the eval harness uses `_active` for per-doc/per-query aggregation, while an external layer calls
# set_usage_sink() to route EVERY billable UsageRecord to its own ledger. Default None = today's
# behavior (record_usage is a no-op unless an eval capture is active), so the engine is
# byte-identical with no sink installed. Not a ContextVar: usage spans the whole request, not a
# nested block, and there's exactly one installed ledger — a module global is the right scope.
_sink: "Callable[[UsageRecord], None] | None" = None


def set_usage_sink(fn: "Callable[[UsageRecord], None] | None") -> None:
    """Install (or clear, with None) the always-on usage sink. An external layer routes billable
    usage to its ledger here; the default None keeps the engine's no-sink behavior unchanged."""
    global _sink
    _sink = fn


def get_sink() -> "Callable[[UsageRecord], None] | None":
    """The currently-installed always-on usage sink (None when none). The explicit read behind the
    GUARDED default-install (`stoa.usage_sink.install_default_usage_sink`): create_app installs the
    engine's local sink ONLY when `get_sink() is None`, so an overlay that installed its own sink BEFORE
    create_app (managed) always WINS regardless of call order."""
    return _sink


def usage_listening() -> bool:
    """True when an always-on usage sink is installed — the signal the streamed-answer path uses
    to decide whether to do the extra work of requesting + emitting token usage.
    With NO sink it's False, so the hot path stays byte-identical: no stream_options on the
    request, no accumulation, no emit. Deliberately gated on the SINK (not the eval `_active`
    meter): the eval harness installs no sink and already counts synthesis output deterministically
    (eval/run.py), so keeping stream() metering-free under eval avoids double-counting it."""
    return _sink is not None


@dataclass(frozen=True)
class UsageRecord:
    task: str                 # "describe"|"contextualize"|"extract"|"reconcile"|"embed"|"chat"
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    # Attribution: default None → byte-identical self-host/eval. A per-tenant provider
    # stamps tenant/identity/model onto each record it emits — carried on the provider
    # INSTANCE, NOT a contextvar (contextvars reset on the raw ingest thread, so they'd lose
    # attribution there). The engine only stamps model_id (the one thing it always knows).
    tenant_id: uuid.UUID | None = None
    brain_id: uuid.UUID | None = None
    identity_id: uuid.UUID | None = None
    model_id: str | None = None


@dataclass
class _TaskTotals:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class UsageTotals:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    calls: int = 0
    by_task: dict[str, _TaskTotals] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        """Input + output tokens (cache_read/cache_write tracked separately, not counted here).
        A later cost gate uses this as the billable-tokens proxy — cache tokens are excluded
        deliberately, so the gate author counts them in consciously if needed."""
        return self.input_tokens + self.output_tokens


class UsageMeter:
    def __init__(self) -> None:
        self._t = UsageTotals()

    def add(self, rec: UsageRecord) -> None:
        t = self._t
        t.calls += 1
        t.input_tokens += rec.input_tokens
        t.output_tokens += rec.output_tokens
        t.cache_read_tokens += rec.cache_read_tokens
        t.cache_write_tokens += rec.cache_write_tokens
        bt = t.by_task.setdefault(rec.task, _TaskTotals())
        bt.calls += 1
        bt.input_tokens += rec.input_tokens
        bt.output_tokens += rec.output_tokens
        bt.cache_read_tokens += rec.cache_read_tokens
        bt.cache_write_tokens += rec.cache_write_tokens

    def totals(self) -> UsageTotals:
        return self._t


def active_meter() -> "UsageMeter | None":
    return _active.get()


def record_usage(rec: UsageRecord) -> None:
    """Route a usage record to (a) the eval meter if a capture is active, and (b) the always-on
    usage sink if one is installed. No-op when neither is set (the hot chat path
    pays nothing — byte-identical to no sink). Never raises: a sink that throws must not break the
    LLM call it's metering (resiliency), so its failure is swallowed at this boundary."""
    meter = _active.get()
    if meter is not None:
        meter.add(rec)
    sink = _sink
    if sink is not None:
        try:
            sink(rec)
        except Exception:   # noqa: BLE001 — a billing-sink failure must never break the LLM call
            # Fail-open (never raise into the metered call) BUT never silent: a persistently
            # throwing ledger (DB down / sink bug) would otherwise drop every usage record —
            # silent data loss. Log it so a broken usage sink is detectable (repo "no silent
            # failures" rule). warning (not error): a flapping ledger shouldn't page, but must be seen.
            log.warning("usage sink raised; record dropped (task=%s)", rec.task, exc_info=True)


@contextlib.contextmanager
def usage_capture():
    """Activate a fresh meter for the duration of the block; restore the previous one after
    (so nested captures don't leak). Yields the meter so the caller can read totals()."""
    meter = UsageMeter()
    token = _active.set(meter)
    try:
        yield meter
    finally:
        _active.reset(token)


def estimate_cost_usd(totals: UsageTotals, *, input_per_mtok: float,
                      output_per_mtok: float) -> float:
    """Derived dollar view (NEVER the gate). input/output priced per 1M tokens."""
    return (totals.input_tokens / 1e6) * input_per_mtok + \
           (totals.output_tokens / 1e6) * output_per_mtok
