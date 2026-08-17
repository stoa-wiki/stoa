"""The composition keystone seam — create_app() is parameterized so an external overlay can inject
routers / middleware / lifespan-hooks / providers / settings WITHOUT editing the engine. Every
default must keep today's zero-config behavior byte-identical; the rest of the suite is the
regression guard, and these tests pin the new seams.

None of these tests needs a database: create_app() itself does no DB I/O, and TestClient only runs
the lifespan (the DB-touching sweep) when used as a context manager. The one lifespan-hook test
monkeypatches the sweep's recovery call to a no-op (mirrors test_app_lifespan.py)."""
from contextlib import asynccontextmanager

from fastapi import APIRouter
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

import stoa.api.app as appmod
import stoa.mcp.server as mcpmod
from stoa.api import deps
from stoa.config import Settings
from stoa.providers.llm import FakeLLM


# ---------------------------------------------------------------------------------------------
# R1 — call-time defaults. settings/session_factory must be read from deps AT CALL TIME, never
# bound as signature defaults at import (that would freeze the pre-monkeypatch globals and break
# the conftest fixtures that patch deps AFTER import).
# ---------------------------------------------------------------------------------------------
def test_defaults_are_read_from_deps_at_call_time(monkeypatch):
    # Distinct sentinels, installed AFTER import (as the conftest fixtures do). A fresh Settings()
    # is a NEW object identity in none-mode, so create_app() building against it proves the value
    # was read now — not the original deps._settings captured at def-time.
    sentinel_settings = Settings()
    sentinel_factory = object()  # never called during construction, so a bare marker is enough
    monkeypatch.setattr(deps, "_settings", sentinel_settings)
    monkeypatch.setattr(deps, "_session_factory", sentinel_factory)

    app = appmod.create_app()

    assert app.state.settings is sentinel_settings
    assert app.state.session_factory is sentinel_factory


def test_explicit_settings_and_session_factory_override_deps(monkeypatch):
    # Passing them explicitly wins over the deps globals.
    monkeypatch.setattr(deps, "_settings", Settings())
    monkeypatch.setattr(deps, "_session_factory", object())
    my_settings = Settings()
    my_factory = object()

    app = appmod.create_app(settings=my_settings, session_factory=my_factory)

    assert app.state.settings is my_settings
    assert app.state.session_factory is my_factory


# ---------------------------------------------------------------------------------------------
# Injected providers thread into BOTH the MCP build and the ingest-recovery sweep.
# ---------------------------------------------------------------------------------------------
def test_injected_provider_reaches_mcp_build_and_sweep(monkeypatch):
    real_build = mcpmod.build_mcp_server
    captured: dict = {}

    def _spy(**kw):
        captured.update(kw)
        return real_build(**kw)

    monkeypatch.setattr(mcpmod, "build_mcp_server", _spy)

    marker = FakeLLM(responses=[""])
    app = appmod.create_app(providers={"llm": marker})

    # 1) the MCP server closes over the injected llm...
    assert captured["providers"]["llm"] is marker
    # ...while un-injected keys fell back to freshly-built providers (today's behavior).
    assert captured["providers"]["storage"] is not marker
    assert captured["providers"]["converter"] is not marker

    # 2) _sweep resolves through the SAME helper, so the injected llm reaches it too; an
    #    un-injected key falls through to the builder (proving per-key win + fallback).
    resolve = app.state.resolve_provider
    assert resolve("llm", lambda s: object()) is marker
    assert resolve("storage", lambda s: "BUILT-FROM-SETTINGS") == "BUILT-FROM-SETTINGS"


# ---------------------------------------------------------------------------------------------
# extra_routers mount BEFORE the SPA catch-all so the GET '/{full_path:path}' shell can't
# shadow them; the existing mount order (bare_mcp_route -> /mcp mount -> SPA) is preserved.
# ---------------------------------------------------------------------------------------------
def test_extra_router_is_reachable_and_not_shadowed_by_spa(tmp_path, monkeypatch):
    # A real built-SPA layout: index.html present so _mount_spa registers its catch-all. If an
    # extra router were included AFTER the catch-all, this GET would 404 (the catch-all's "api/"
    # guard) instead of hitting the router.
    (tmp_path / "index.html").write_text("<!doctype html><title>SPA_SHELL</title>")
    settings = Settings(static_dir=str(tmp_path))

    extra = APIRouter()

    @extra.get("/api/example/ping")
    def _ping() -> dict:
        return {"pong": True}

    app = appmod.create_app(settings=settings, extra_routers=[extra])
    # Enter the lifespan (with the DB-touching startup sweep no-op'd, per test_app_lifespan.py) so
    # the MCP session manager's task group is live — required for a request routed INTO /mcp.
    monkeypatch.setattr(appmod, "recover_orphaned_jobs", lambda *a, **k: None)
    with TestClient(app) as client:
        r = client.get("/api/example/ping")
        assert r.status_code == 200
        assert r.json() == {"pong": True}

        # Existing surfaces still resolve and the SPA still serves.
        assert client.get("/api/health").status_code == 200
        spa = client.get("/some/client/route")
        assert spa.status_code == 200 and "SPA_SHELL" in spa.text

        # /mcp resolves to the MOUNT, never the SPA shell (a GET is not a valid MCP call — the
        # transport 4xxs — but it must NOT be masked as index.html by the catch-all).
        mcp = client.get("/mcp")
        assert mcp.status_code != 404
        assert "SPA_SHELL" not in mcp.text


# ---------------------------------------------------------------------------------------------
# extra_middleware is installed; the existing auth-gated security/CORS middleware is
# untouched (regressions caught by the wider suite). Light proof: an added middleware runs.
# ---------------------------------------------------------------------------------------------
def test_extra_middleware_runs():
    class _MarkerMW(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            resp = await call_next(request)
            resp.headers["X-Extra-MW"] = "ran"
            return resp

    app = appmod.create_app(extra_middleware=[_MarkerMW])
    client = TestClient(app)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.headers.get("X-Extra-MW") == "ran"


# ---------------------------------------------------------------------------------------------
# lifespan_hooks — each hook is an async-CM factory taking `app`; entered inside the existing
# lifespan (after the sweep/MCP-session setup) and unwound on shutdown.
# ---------------------------------------------------------------------------------------------
def test_lifespan_hook_enter_and_exit_fire(monkeypatch):
    # Keep the startup sweep off the DB (mirrors test_app_lifespan.py).
    monkeypatch.setattr(appmod, "recover_orphaned_jobs", lambda *a, **k: None)

    events: list[str] = []

    @asynccontextmanager
    async def _hook(app):
        events.append("enter")
        try:
            yield
        finally:
            events.append("exit")

    with TestClient(appmod.create_app(lifespan_hooks=[_hook])):
        assert events == ["enter"]  # entered during startup, before the app serves
    assert events == ["enter", "exit"]  # exited on shutdown


# ---------------------------------------------------------------------------------------------
# R6 — byte-identical default. No-arg create_app() still resolves the deps globals and keeps the
# none-mode surface (interactive docs ON, health reachable).
# ---------------------------------------------------------------------------------------------
def test_no_arg_default_is_unchanged():
    app = appmod.create_app()
    assert app.state.settings is deps._settings
    assert app.state.session_factory is deps._session_factory

    client = TestClient(app)
    assert client.get("/api/health").json() == {"status": "ok"}
    # none-mode keeps interactive docs enabled (auth modes turn them off).
    assert client.get("/openapi.json").status_code == 200


# ---------------------------------------------------------------------------------------------
# app.state is the SINGLE injection channel. create_app(settings=) stashes the resolved
# settings on app.state.settings, which the /api request path reads (get_settings_dep →
# request.app.state) for auth ENFORCEMENT. So injecting `settings=<auth on>` ALONE flips both
# construction-time config AND enforcement — no deps._settings poke, and no boot guard, are needed.
# These tests pin that create_app builds against whatever settings it's handed, INDEPENDENT of the
# deps global (the old auth_mode-mismatch guard was removed with the poke).
# ---------------------------------------------------------------------------------------------
def _valid_oidc_settings() -> Settings:
    """A fully-valid oidc Settings that validate_auth_config() accepts (so create_app builds it) --
    mirrors the recipe in test_create_app_boots_in_oidc_mode. No DB is touched at construction, so
    this builds without a database."""
    return Settings(
        auth_mode="oidc",
        auth_oidc_issuer="https://cognito-idp.us-west-2.amazonaws.com/us-west-2_test",
        auth_oidc_client_id="testclient",
        auth_session_secret="x" * 40,
        auth_oidc_redirect_url="https://example.cloudfront.net/api/auth/callback",
    )


def test_create_app_builds_regardless_of_deps_global(monkeypatch):
    # (a) matching none/none -> builds.
    monkeypatch.setattr(deps, "_settings", Settings())
    app = appmod.create_app(settings=Settings())
    assert app.state.settings.auth_mode == "none"

    # (b) the shipped no-arg path (settings=None) is byte-identical -> builds, resolves the global.
    app2 = appmod.create_app()
    assert app2.state.settings is deps._settings

    # (c) an auth-ON settings= over a none-mode deps global builds fine -- no mismatch guard exists
    #     anymore. app.state carries the auth-ON settings the request path enforces on; the deps
    #     global is untouched. This is exactly the overlay's zero-poke composition.
    monkeypatch.setattr(deps, "_settings", Settings())
    assert deps._settings.auth_mode == "none"
    app3 = appmod.create_app(settings=_valid_oidc_settings())
    assert app3.state.settings.auth_mode == "oidc"
    assert deps._settings.auth_mode == "none"  # global NOT repointed by create_app
