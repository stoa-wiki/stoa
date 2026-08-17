"""Job-kind registry + per-tenant fairness hook (the ingest-runner seams).

Two seams an external layer can hook WITHOUT editing the runner:

1. **Job-kind registry.** `resume_job` used to dispatch on `job.kind` with a hardcoded if/elif over
   the built-in kinds. Now every kind is a registered handler; an external layer can `register` a NEW
   kind (connector-sync, maintenance-agent, ...) at import and the recovery sweep will resume it, with
   no change to this file. `dispatch` on an UNKNOWN kind is a safe no-op returning None — byte-identical
   to the runner's historical fall-through (a kind with no handler was simply skipped).

2. **Per-tenant fairness hook.** `should_claim(job)` gates whether the recovery sweep reclaims a
   given orphaned job. The DEFAULT hook is None -> claims everything -> byte-identical single-user
   behavior. An external layer can install a hook to defer a noisy tenant's jobs (fair scheduling) by
   returning False for them, leaving them 'running' for a later tick / a peer to pick up.

Both default to inert: no handler-less dispatch raises, and no installed hook == claim-all. The
engine registers exactly its built-in kinds (see runner.py) and never installs a fairness hook."""
from __future__ import annotations

import logging
from typing import Callable

log = logging.getLogger(__name__)

# --- Part A: job-kind registry --------------------------------------------------------------
_HANDLERS: dict[str, Callable[..., object]] = {}


def register(kind: str, handler: Callable[..., object]) -> None:
    """Register (or replace) the handler for a job kind. An external layer calls this at import to add
    a new kind; the runner calls it for each built-in kind."""
    _HANDLERS[kind] = handler


def dispatch(kind: str, **kwargs) -> object | None:
    """Route to the handler for `kind`, passing kwargs straight through. An unknown/unregistered
    kind is a SAFE NO-OP returning None — matching resume_job's historical if/elif fall-through
    (a kind with no branch was silently skipped, never mis-dispatched or raised).

    kwargs contract: a handler declares its required kwargs and swallows the rest via **_ignored,
    so a typo'd REQUIRED kwarg surfaces loudly as a TypeError (good — fail fast), but a typo'd
    EXTRA kwarg is silently dropped into **_ignored (handler authors: extras are ignored)."""
    handler = _HANDLERS.get(kind)
    if handler is None:
        return None
    return handler(**kwargs)


def registered_kinds() -> list[str]:
    """The sorted list of currently-registered kinds (built-ins + any externally-registered)."""
    return sorted(_HANDLERS)


# --- Part B: per-tenant fairness hook -------------------------------------------------------
_fairness_hook: Callable[[object], bool] | None = None


def set_fairness_hook(fn: Callable[[object], bool] | None) -> None:
    """Install (or clear, with fn=None) the per-tenant claim-fairness hook. An external layer sets this
    to gate reclaiming a job by tenant (noisy-neighbor throttling); DEFAULT None == claim all == the
    single-user/self-host behavior is byte-identical."""
    global _fairness_hook
    _fairness_hook = fn


def should_claim(job) -> bool:
    """Whether the recovery sweep should reclaim this orphaned job. No hook installed -> True (claim
    everything). A hook returning False defers this job's reclaim (the fair-scheduling
    lever); the sweep leaves it untouched for a later tick / a healthy peer.

    DEGRADE FAIL-OPEN on a raising hook: fairness is a NON-security scheduling optimization (unlike
    the session-open tenant-scope hook, which must fail CLOSED for security), so a hook that raises must not
    abort the whole recovery sweep — worse, the un-wrapped startup sweep would fail app boot, killing
    orphaned-job recovery for EVERY tenant, not just the noisy one. So on hook error we claim-all +
    log; worst case a noisy tenant isn't throttled for one sweep. No silent failure — it's logged."""
    if _fairness_hook is None:
        return True
    try:
        return _fairness_hook(job)
    except Exception:  # noqa: BLE001 — a fairness (non-security) hook error must not abort recovery
        log.exception("fairness hook raised; claiming job %s (degrade to default)",
                      getattr(job, "id", "?"))
        return True
