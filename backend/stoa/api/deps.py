from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from stoa.config import Settings
from stoa.db import apply_session_open_hook, make_session_factory
from stoa.providers.document import DocumentConverter, get_converter
from stoa.providers.llm import LLMProvider, get_llm
from stoa.providers.storage import StorageProvider, get_storage

if TYPE_CHECKING:
    from stoa.auth.identity import Identity

# A single settings instance + session factory per process.
_settings = Settings()
_session_factory = make_session_factory(_settings)

# Per-call LLM resolver on the /api path. MIRRORS the MCP surface's
# llm_resolver (mcp/server.py:44-46): a callable (settings, session, ident) -> LLMProvider that
# answers "whose credentials do we call under?" per request. Default None = today's behavior:
# get_llm_dep builds get_llm(effective_settings(...)), so the single-user / self-host /api path is
# BYTE-IDENTICAL. An optional deployment layer can install a resolver that returns a per-tenant
# BYO-key provider (credentials.resolve_model_config_for) so an /api call answers under the CALLER's
# keys, resolved per request rather than closed over at boot. Not a ContextVar — one process-wide
# hook, same scope rationale as eval.usage._sink / api.spend._spend_gate.
_llm_resolver: "Callable[[Settings, Session, Identity | None], LLMProvider] | None" = None


def set_llm_resolver(
        fn: "Callable[[Settings, Session, Identity | None], LLMProvider] | None") -> None:
    """Install (or clear, with None) the per-call /api LLM resolver. An optional deployment layer can
    install a resolver that builds a per-tenant provider from the caller's BYO keys; the default None
    keeps the engine's get_llm(effective_settings(...)) path unchanged (byte-identical)."""
    global _llm_resolver
    _llm_resolver = fn


def _from_app_state(request: "Request | None", attr: str, default):
    """Resolve `attr` from the app's own injected state (request.app.state), falling back to the
    process global when there's no request or no injected value. One home for the RT-A-sensitive read —
    and the single place the `is not None` fallback rule lives, so all three deps stay consistent (a
    falsy-but-not-None injected value must WIN over the global, never be silently discarded like `or`
    would). This is a plain function (NOT a FastAPI dependency), so its `Request | None` annotation is
    safe — the RT-A body-field trap only applies to the public deps below."""
    state = getattr(getattr(request, "app", None), "state", None)
    value = getattr(state, attr, None)
    return value if value is not None else default


def get_settings_dep(request: Request = None) -> Settings:  # noqa: RUF013 — see RT-A note
    # Prefer the app's own injected settings (request.app.state), fall back to the process
    # global. RT-A: the annotation MUST be the bare `Request = None`. `Request | None = None` /
    # `Optional[Request]` make FastAPI read `request` as a request-BODY field → FastAPIError at
    # create_app() → the whole app fails to build. A default is required so direct calls (tests) work.
    # Do NOT change this annotation.
    return _from_app_state(request, "settings", _settings)


def get_session_factory_dep(request: Request = None) -> sessionmaker[Session]:  # noqa: RUF013 — RT-A
    """The session factory, exposed as a dependency so background tasks (which run after the
    request session is closed) can open their own session. Overridable in tests to point the
    background runner at the test database — mirrors the get_session override.
    Prefer app.state, fall back to the process global. See the RT-A annotation note above."""
    return _from_app_state(request, "session_factory", _session_factory)


def get_session(request: Request = None) -> Iterator[Session]:  # noqa: RUF013 — RT-A
    """FastAPI dependency: a DB session that commits on success, rolls back on error. The factory
    is resolved from app.state (fallback: the module global). See the RT-A annotation note."""
    factory = _from_app_state(request, "session_factory", _session_factory)
    session = factory()
    try:
        # The session-open seam: an optional deployment layer can scope this session to a tenant
        # (no-op by default). INSIDE the try so a raising hook still hits finally:close() — no
        # leaked pooled connection.
        apply_session_open_hook(session)
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# NOTE: `settings` is a sub-dependency (Depends), NOT a plain default arg. If it were a
# bare `settings: Settings | None = None`, FastAPI would read the Settings model as a
# second request-body field and force body-embedding, breaking the real request body.
def get_storage_dep(settings: Settings = Depends(get_settings_dep)) -> StorageProvider:
    return get_storage(settings)


def get_llm_dep(settings: Settings = Depends(get_settings_dep),
                session: Session = Depends(get_session)) -> LLMProvider:
    # If an optional deployment layer installed a per-call resolver, it answers "whose
    # credentials" for THIS request — mirrors mcp/server.py:44-46. We pass (settings, session, ident);
    # ident is None on the /api path here — wiring current_identity in here would make it a
    # further Depends sub-dependency (it is), which is intentionally deferred: the DEFAULT resolver
    # ignores ident anyway, and a resolver that needs it resolves it itself. When NO resolver is
    # installed (self-host) this is BYTE-IDENTICAL to before: resolve EFFECTIVE settings (DB
    # overlay over env, so UI-saved provider/model settings take effect with no restart; a blank
    # settings row falls back to env unchanged) and build the provider from them.
    resolver = _llm_resolver
    if resolver is not None:
        return resolver(settings, session, None)
    from stoa.settings_store import effective_settings
    return get_llm(effective_settings(settings, session))


def get_converter_dep(settings: Settings = Depends(get_settings_dep)) -> DocumentConverter:
    return get_converter(settings)
