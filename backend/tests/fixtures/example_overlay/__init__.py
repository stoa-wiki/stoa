"""A MINIMAL example overlay that composes on top of the `stoa` engine.

This tiny example proves the engine's extension seams end-to-end: an external layer can add a
router + a provider + lifecycle hooks onto the engine BY IMPORT, touching no engine source.

Hard rule this module embodies: **it imports ONLY from `stoa.*`.** If composing the overlay ever
required editing the engine, a seam would be insufficient — the fact that this file needs none is
the proof the seams are complete.

It exercises, all at once, the composition seams:
  - create_app(extra_routers=, providers=, lifespan_hooks=)  — the composition entrypoint
  - providers={"llm": MARKER_LLM}                            — an overlay-supplied provider wins
  - stoa.db.set_session_open_hook(...)                       — per-session hook (all session paths)
  - stoa.ingest.jobkinds.register(...)                       — a custom background-job kind
  - stoa.eval.usage.set_usage_sink(...)                      — the always-on usage sink

`build_example_app()` wires the module-level seams as an IMPORT side effect would in a real overlay,
then returns the composed FastAPI app. The recorders on `overlay_state()` stand in for an overlay's
real ledgers so the test can assert each seam actually fired. The test resets these globals
afterward (autouse fixture) so nothing leaks into the rest of the suite.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field

from fastapi import APIRouter, FastAPI
from sqlalchemy.orm import Session

import stoa.db as _db
from stoa.api.app import create_app
from stoa.eval import usage as _usage
from stoa.eval.usage import UsageRecord
from stoa.ingest import jobkinds as _jobkinds
from stoa.providers.llm import FakeLLM


class _MarkerLLM(FakeLLM):
    """A distinct FakeLLM subclass so the composition test can assert the overlay's provider (by
    IDENTITY) is what create_app resolves at the MCP/sweep seam — not a coincidentally-equal default.
    A real overlay would inject its own provider here instead."""


# The single overlay-supplied provider instance the test asserts on by identity.
MARKER_LLM = _MarkerLLM(responses=[""])


@dataclass
class OverlayState:
    """The overlay's in-memory "ledgers" — stand-ins for a real overlay's per-session log,
    job-dispatch queue, and usage ledger. The test reads these to prove each seam fired; the autouse
    fixture resets the process-global seams around the test."""
    session_opens: list[Session] = field(default_factory=list)      # session hook: sessions seen
    dispatched: list[dict] = field(default_factory=list)            # job kind: kwargs of dispatched jobs
    usage_records: list[UsageRecord] = field(default_factory=list)  # usage sink: recorded usage
    lifespan_events: list[str] = field(default_factory=list)        # lifespan hook: up/down

    def reset(self) -> None:
        self.session_opens.clear()
        self.dispatched.clear()
        self.usage_records.clear()
        self.lifespan_events.clear()


_STATE = OverlayState()


def overlay_state() -> OverlayState:
    """The shared recorder the composed app's seams write to (and the test reads)."""
    return _STATE


# --- the overlay's composed pieces ----------------------------------------------------------------

example_router = APIRouter()


@example_router.get("/api/example/ping")
def _example_ping() -> dict:
    """An overlay-only endpoint. Here it just proves an overlay router bolts on ahead of the SPA
    catch-all (so it is reachable and not shadowed by the client shell)."""
    return {"source": "overlay"}


def _session_open_hook(session: Session) -> None:
    """Fires at the top of EVERY DB session (all session paths). A real overlay could run a
    `SET LOCAL` here to scope the transaction; this stand-in just records that it fired for the given
    session. Tolerates the startup context (never raises), matching the seam's contract."""
    _STATE.session_opens.append(session)


def _overlay_job_handler(**kwargs) -> str:
    """The handler for a custom job kind the overlay registers. Records the dispatch kwargs and
    returns a marker the test asserts on."""
    _STATE.dispatched.append(kwargs)
    return "overlay-ran"


def _usage_sink(rec: UsageRecord) -> None:
    """The always-on usage sink. A real overlay could write to a metering ledger; this stand-in
    records the record so the test can prove record_usage() routed to it."""
    _STATE.usage_records.append(rec)


@contextlib.asynccontextmanager
async def _overlay_lifespan(app: FastAPI):
    """A lifespan hook: an async-CM factory taking `app`, entered inside the engine lifespan and
    unwound on shutdown. A real overlay could open/close its own clients here."""
    _STATE.lifespan_events.append("overlay-up")
    try:
        yield
    finally:
        _STATE.lifespan_events.append("overlay-down")


def _install_seams() -> None:
    """Wire the module-level (process-global) seams. In a real overlay this runs as an import side
    effect; here build_example_app calls it so the test controls timing + reset."""
    _db.set_session_open_hook(_session_open_hook)
    _jobkinds.register("overlay_kind", _overlay_job_handler)
    _usage.set_usage_sink(_usage_sink)


def build_example_app() -> FastAPI:
    """Compose the example overlay onto the engine and return the app.

    This is the ONE call that demonstrates the whole seam set: it installs the global session/job/
    usage seams, then calls `create_app` injecting the overlay router, the overlay provider, and the
    overlay lifespan hook — no engine source touched. We pass NO `settings=` so construction uses the
    process-global none-mode Settings. Enabling auth would just mean passing `settings=<auth on>`
    here: the /api request path reads auth_mode from `app.state.settings` (set by create_app), so an
    overlay flips enforcement through this same channel with no globals poke — out of scope for this
    composition proof."""
    _install_seams()
    return create_app(
        extra_routers=[example_router],
        providers={"llm": MARKER_LLM},
        lifespan_hooks=[_overlay_lifespan],
    )
