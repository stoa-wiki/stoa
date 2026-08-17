"""The ENQUEUE seam — the one process-wide chokepoint every background job passes through
between "we decided to run this job" and "the run-later primitive fires".

Why this seam exists
--------------------
Background jobs (analyze/commit/reanalyze/reembed + the recovery-sweep resume) are kicked off today
by HARDCODED run-later mechanisms at ~7 sites: the `/api` routes call FastAPI `BackgroundTasks
.add_task`, the MCP ingest tool spawns a raw `threading.Thread`, and the recovery sweep runs
`resume_job` inline. All in-process. There is no durable queue: a process death before the worker
claims the job leaves it `pending` (see mcp/tools.py). A durable queue (Celery/SQS) is exactly what an
external layer would add — but it must NOT fork the engine to install one. So the engine ships
this inert seam: the single point where an installed dispatcher can intercept the enqueue and route it
to a real queue instead. Same `set_*` process-global pattern as `set_llm_resolver` / `set_spend_gate` /
`set_job_tenant_resolver` (a module global, NOT a ContextVar: the MCP path is a raw thread where
contextvars reset, a job spans the whole enqueue, and there is exactly one dispatcher — a
module global is the right scope).

The shape (and why it is shaped THIS way — RT-6)
------------------------------------------------
`dispatch(run, *, job_id, kind)` takes TWO different things:

  • `run` — the SITE's own run-later primitive, already closed over its live, non-serializable objects
    (session_factory / storage / converter / llm / the request's BackgroundTasks). Calling `run()`
    fires that primitive exactly as the site does today.
  • `job_id` + `kind` — the durable JOB IDENTITY.

RT-6 (the serialization boundary): a real durable queue CANNOT pickle `run` — it closes over live
provider objects and a live DB session factory. So an enqueueing dispatcher IGNORES `run`
entirely and enqueues by IDENTITY (`job_id` + `kind`); its worker later reconstructs everything it
needs from the persisted `IngestJob.job_input` (via `resume_job`, which is kind-aware). That is why
the identity is a first-class, mandatory part of the signature and `run` is "the same-process fallback"
rather than "the thing to serialize". Note: only `analyze`/`reembed` jobs persist a `job_input` for
worker-side reconstruction today; `commit`/`reanalyze` carry no `job_input` (they're not
sweep-recoverable by default) — a durable-queue dispatcher that wants to reconstruct those must persist
their inputs first.

  • DEFAULT (no dispatcher installed — the self-host path): `dispatch` calls `run()` inline, NOW,
    synchronously, on the calling thread. This is BYTE-IDENTICAL to the pre-seam code. It matters
    beyond "no behavior change": at the `/api` sites `run` is `lambda: background.add_task(...)`, and
    calling it inline registers the BackgroundTask DURING the request — so under Starlette's TestClient
    the task still runs synchronously before the response returns, preserving the timing many tests
    depend on (post-then-immediately-assert-terminal-state). The seam wraps ONLY the run-later
    primitive; any synchronous pre-flight (e.g. the MCP `storage.put` + traversal guard) stays BEFORE
    the `dispatch()` call, never inside `run` (RT-10).
  • INSTALLED: `dispatch` hands `run`, `job_id`, `kind` to the installed dispatcher and does
    NOT call `run` itself. An enqueueing dispatcher persists/enqueues by identity and returns; a
    same-process dispatcher that wanted the old behavior could choose to call `run()` — but the engine
    never assumes it does.

Inert by default: with no dispatcher installed the engine's every enqueue path is unchanged.
"""
from __future__ import annotations

import uuid
from typing import Callable

# Process-global enqueue dispatcher. Default None = today's behavior: `dispatch` calls the
# site's own run-later primitive inline, so the engine's every enqueue path is BYTE-IDENTICAL
# with nothing installed. See the module docstring for why this is a module global, not a ContextVar.
_dispatcher: "Callable[..., None] | None" = None


def set_dispatcher(fn: "Callable[..., None] | None") -> None:
    """Install (or clear, with fn=None) the process-wide enqueue dispatcher. An external layer can
    install a dispatcher that enqueues each job onto a durable queue (Celery/SQS) BY IDENTITY
    (job_id/kind) — ignoring the same-process `run` fallback (RT-6: `run` closes over live,
    non-serializable providers a real queue can't pickle; the worker rebuilds from the persisted
    IngestJob.job_input instead). The default None keeps the engine's in-process behavior
    unchanged (byte-identical self-host)."""
    global _dispatcher
    _dispatcher = fn


def dispatch(run: "Callable[[], None]", *, job_id: uuid.UUID, kind: str) -> None:
    """The single enqueue chokepoint every background job passes through.

    `run` is the calling site's own run-later primitive (already closed over its live providers /
    BackgroundTasks); `job_id` + `kind` are the durable job identity.

    No dispatcher installed (self-host) → call `run()` INLINE, now, on this thread — the
    byte-identical default (at an `/api` site `run` registers a BackgroundTask during the request, so
    TestClient's synchronous-before-response timing is preserved). An installed dispatcher receives
    `run`, `job_id`, `kind` and decides what to do; an enqueueing dispatcher does NOT call `run` — it
    persists by identity and its worker reconstructs from IngestJob.job_input (RT-6)."""
    dispatcher = _dispatcher
    if dispatcher is None:
        run()  # byte-identical default: fire the site's own run-later primitive inline, now
        return
    dispatcher(run, job_id=job_id, kind=kind)
