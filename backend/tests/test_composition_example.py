"""COMPOSITION PROOF — the end-to-end test for the engine's extension seams.

The engine exposes extension "seams" so an external layer can compose a router + provider +
lifecycle hooks ON TOP of the `stoa` engine WITHOUT forking it. Each seam has its own focused test
(test_session_open_hook / test_jobkind_registry / test_usage_meter / test_ownership_hook / …). This
is the capstone that proves them TOGETHER: a single, minimal example overlay
(`tests.fixtures.example_overlay`) that imports ONLY `stoa.*` and bolts a router + a provider + the
session/job/usage seams onto `create_app`, all at once — while the engine still boots standalone
with none of that wiring. If this stays green, the extension boundary holds: the overlay is
ADDITIVE (composed by import), not a fork (edits to the engine).

The example overlay is a deliberately tiny stand-in kept under tests/. The whole point is that it
needs NO engine edits — if this test ever forces one, a seam is insufficient and that's a real
finding.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import stoa.db as db
from stoa.eval import usage
from stoa.eval.usage import UsageRecord, record_usage
from stoa.ingest import jobkinds


@pytest.fixture(autouse=True)
def _reset_all_seams():
    """AUTOUSE, defence-in-depth reset of EVERY process-global seam this proof installs, so a leaked
    global can't corrupt the rest of the suite (the exact hazard each per-seam test guards). Mirrors
    the reset patterns of the focused seam tests:
      - session-open hook -> test_session_open_hook.py (`db._on_session_open = None`)
      - job-kind registry + fairness hook -> test_jobkind_registry.py (snapshot/restore _HANDLERS
        + set_fairness_hook); import runner first so the built-in kinds are registered before we snapshot
      - usage sink -> test_usage_meter.py (`set_usage_sink(None)`)
    Snapshot BEFORE the test body wires the overlay; restore in `finally` so it runs even on failure.
    """
    import stoa.ingest.runner  # noqa: F401 — triggers built-in job-kind registration before snapshot

    saved_handlers = dict(jobkinds._HANDLERS)
    saved_fairness = jobkinds._fairness_hook
    db._on_session_open = None
    usage.set_usage_sink(None)
    try:
        yield
    finally:
        db._on_session_open = None
        jobkinds._HANDLERS.clear()
        jobkinds._HANDLERS.update(saved_handlers)
        jobkinds.set_fairness_hook(saved_fairness)
        usage.set_usage_sink(None)


def test_minimal_overlay_composes_on_all_seams():
    """A minimal overlay injects router + provider + session-hook + job-kind + usage-sink onto
    create_app, and every seam is live in the composed app — the whole extension boundary in one test."""
    from tests.fixtures.example_overlay import (
        MARKER_LLM,
        build_example_app,
        overlay_state,
    )

    state = overlay_state()
    state.reset()  # clean recorders for this run (the module-level lists are the overlay's "ledgers")

    app = build_example_app()
    assert isinstance(app, FastAPI)

    # Providers seam: the overlay-supplied provider wins at the seam create_app threads into the MCP
    # build + the recovery sweep. resolve_provider(key, build) returns the injected instance for an
    # injected key WITHOUT calling `build` (the today's-behavior fallback factory) — so identity proves
    # the override is in effect, not a coincidentally-equal default.
    sentinel = object()
    assert app.state.resolve_provider("llm", lambda _s: sentinel) is MARKER_LLM

    # Enter the lifespan (TestClient context-manager) so the composed app boots for real: MCP session
    # manager + the ingest-recovery sweep + the overlay's injected lifespan hook all run.
    with TestClient(app) as client:
        # lifespan_hooks: the overlay's async-CM hook entered on startup.
        assert state.lifespan_events == ["overlay-up"]

        # Engine route works in the composed app.
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json() == {"status": "ok"}

        # extra_routers: the overlay router is bolted on BEFORE the SPA catch-all, so it is reachable
        # and NOT shadowed by the GET `/{full_path}` shell.
        r_ping = client.get("/api/example/ping")
        assert r_ping.status_code == 200
        assert r_ping.json() == {"source": "overlay"}

        # session-open hook: a DB-touching request fires the installed on-session-open hook on the
        # REQUEST path (not just the startup sweep). Clear the recorder first (startup already fired
        # it), then drive a real DB request and prove the overlay's hook ran for THAT session.
        state.session_opens.clear()
        r_brains = client.get("/api/brains")
        assert r_brains.status_code == 200
        assert len(state.session_opens) >= 1
        from sqlalchemy.orm import Session as _SASession
        assert all(isinstance(s, _SASession) for s in state.session_opens)

    # lifespan_hooks unwound on shutdown (reverse order on the create_app AsyncExitStack).
    assert state.lifespan_events == ["overlay-up", "overlay-down"]

    # job-kind registry: the overlay-registered custom kind dispatches to the overlay handler with its kwargs.
    assert "overlay_kind" in jobkinds.registered_kinds()
    result = jobkinds.dispatch("overlay_kind", tenant="acme", job_id="j-1")
    assert result == "overlay-ran"
    assert state.dispatched == [{"tenant": "acme", "job_id": "j-1"}]

    # usage sink: the always-on usage sink receives a billable record routed through record_usage.
    rec = UsageRecord(task="chat", input_tokens=123, output_tokens=45)
    record_usage(rec)
    assert state.usage_records == [rec]


def test_engine_still_boots_standalone_without_overlay():
    """The overlay is ADDITIVE, not a fork: importing the shipped ASGI entrypoint builds the plain
    engine app with NO overlay wiring. It's a FastAPI app, and the overlay's /api/example/ping route
    exists ONLY in the composed app — never leaks into the standalone engine."""
    from stoa.asgi import app as engine_app

    assert isinstance(engine_app, FastAPI)
    # The overlay route is absent on the standalone engine (cheap route-table check; no SPA catch-all
    # is mounted in tests since static_dir is unset, so this path would genuinely 404).
    paths = {getattr(route, "path", None) for route in engine_app.routes}
    assert "/api/example/ping" not in paths
