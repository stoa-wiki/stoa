"""Per-request credential resolution on the MCP surface: stoa_ask resolves its LLM PER-CALL from the
authenticated caller, not the boot-time providers["llm"].

The DEFAULT llm_resolver returns the boot-time provider, so single-user / self-host stdio is
byte-identical. A downstream layer injects a resolver that returns a per-tenant LLM (built from that
tenant's BYO keys via credentials.resolve_model_config_for). These focused tests exercise the
resolver WIRING (which LLM the tool body receives) — not a full live MCP loop."""
from __future__ import annotations

import pytest
from sqlalchemy.orm import Session, sessionmaker

from stoa.api import deps
from stoa.mcp import tools
from stoa.providers.llm import FakeLLM


def _factory_over(db_session) -> sessionmaker:
    return sessionmaker(bind=db_session.get_bind(), class_=Session, expire_on_commit=False)


def _ask_fn(mcp):
    return mcp._tool_manager._tools["stoa_ask"].fn


def test_default_resolver_uses_boot_time_llm(db_session, monkeypatch):
    from stoa.mcp.server import build_mcp_server
    boot_llm = FakeLLM(responses=[""])
    captured = {}
    monkeypatch.setattr(tools, "ask_tool",
                        lambda **kw: captured.update(kw) or tools.AskResult(answer="ok", citations=[]))
    mcp = build_mcp_server(settings=deps._settings, session_factory=_factory_over(db_session),
                           providers={"llm": boot_llm})
    out = _ask_fn(mcp)(question="q", brain=None)
    assert out.answer == "ok"
    assert captured["llm"] is boot_llm            # default resolver -> the boot-time provider


def test_custom_resolver_supplies_per_call_llm(db_session, monkeypatch):
    from stoa.mcp.server import build_mcp_server
    boot_llm = FakeLLM(responses=[""])
    per_call_llm = FakeLLM(responses=["tenant"])
    captured = {}
    monkeypatch.setattr(tools, "ask_tool",
                        lambda **kw: captured.update(kw) or tools.AskResult(answer="ok", citations=[]))
    seen_idents = []

    def _resolver(ident):
        seen_idents.append(ident)
        return per_call_llm

    mcp = build_mcp_server(settings=deps._settings, session_factory=_factory_over(db_session),
                           providers={"llm": boot_llm}, llm_resolver=_resolver)
    _ask_fn(mcp)(question="q", brain=None)
    assert captured["llm"] is per_call_llm        # the resolver's per-call LLM, NOT the boot one
    assert len(seen_idents) == 1                   # resolver called once, with the authed caller
    assert seen_idents[0] is not None              # none-mode resolves the implicit owner identity
