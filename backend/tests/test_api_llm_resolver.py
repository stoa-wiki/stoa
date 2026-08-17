"""get_llm_dep gains the SAME injectable resolver shape the MCP surface already has.
Default (no resolver installed) = today's get_llm(effective_settings(...)), so
the single-user / self-host /api path is BYTE-IDENTICAL. An external layer installs a resolver to
return a per-tenant BYO-key / provider PER REQUEST. Mirror test of test_mcp_llm_resolver.py."""
from __future__ import annotations

from stoa.api import deps


def test_llm_resolver_default_is_none():
    """The seam is inert out of the box — no resolver installed on the OSS engine."""
    assert deps._llm_resolver is None


def test_llm_resolver_overridable():
    """set_llm_resolver installs/clears the module-level indirection; clearing restores None."""
    marker = object()
    deps.set_llm_resolver(lambda settings, session, ident: marker)
    try:
        assert deps._llm_resolver is not None
    finally:
        deps.set_llm_resolver(None)
    assert deps._llm_resolver is None


def test_get_llm_dep_default_builds_from_effective_settings(db_session):
    """Default path (resolver None) is byte-identical to today: get_llm(effective_settings(...)).
    We compare against the SAME construction rather than asserting a fixed provider class, so the
    invariant holds whatever provider the env configures."""
    from stoa.providers.llm import LLMProvider, get_llm
    from stoa.settings_store import effective_settings

    assert deps._llm_resolver is None
    expected = get_llm(effective_settings(deps._settings, db_session))
    out = deps.get_llm_dep(settings=deps._settings, session=db_session)
    assert isinstance(out, LLMProvider)
    assert type(out) is type(expected)  # same construction path as before the seam


def test_get_llm_dep_uses_installed_resolver(db_session):
    """With a resolver installed, get_llm_dep returns the resolver's provider and passes it
    (settings, session, ident). ident is None on the /api path today (not yet wired into the
    Depends chain — the default resolver ignores it anyway; an external resolver resolves it itself)."""
    marker = object()
    captured: dict = {}

    def _resolver(settings, session, ident):
        captured["settings"] = settings
        captured["session"] = session
        captured["ident"] = ident
        return marker

    deps.set_llm_resolver(_resolver)
    try:
        out = deps.get_llm_dep(settings=deps._settings, session=db_session)
        assert out is marker  # the resolver's provider, NOT the boot-time get_llm build
        assert captured["session"] is db_session
        assert captured["settings"] is deps._settings
        assert captured["ident"] is None
    finally:
        deps.set_llm_resolver(None)
    assert deps._llm_resolver is None
