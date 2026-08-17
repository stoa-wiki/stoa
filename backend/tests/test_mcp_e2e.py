"""Real-endpoint MCP connectivity gate (RUN_MCP_E2E).

Drives the stoa MCP server as a REAL CLIENT over its real transports and asserts CONNECTIVITY +
response SHAPE — the class of bug (the deployed /mcp 421) that every in-process/localhost test
missed because nothing ever spoke the real wire protocol. Answer QUALITY is NOT asserted here — it
stays owned by the RUN_EVAL full-corpus MCP eval (tests/test_mcp_eval.py). Each gate owns one thing.

TWO LEGS (each skips cleanly if its own prerequisites are absent, so partial environments still run
what they can):
  - Leg A (local stdio): spawn `python -m stoa.mcp` as a subprocess (real stdio transport) against a
    throwaway none-mode brain in the TEST DB with the `fake` LLM. Runs whenever RUN_MCP_E2E=1 + a
    Postgres is reachable.
  - Leg B (deployed): connect to STOA_MCP_URL (the deployed /mcp/ — TRAILING SLASH) over
    Streamable HTTP with `Authorization: Bearer $STOA_MCP_PAT`. Runs only when STOA_MCP_URL +
    STOA_MCP_PAT are set. This is the real-network 421 regression proof (a non-localhost Host
    reaching the real CloudFront URL). Read-only against the persistent demo.

HONEST BOUNDARY: this proves a CONFORMANT Python `mcp` client can reach + use the server. It does
NOT prove a specific third-party client's negotiation (e.g. a client that defaults to a different
transport, or ChatGPT's OAuth-only connect) — that residual needs a per-client manual check.

WHEN TO RE-RUN THE REMOTE LEG (the MCP deploy gate — touch-what-it-tests): after any change to the
/mcp mount, auth adapter, transport-security, or the tool surface, or an infra/deploy change. Point
it at the persistent CloudFront demo:
    RUN_MCP_E2E=1 \
      STOA_MCP_URL="https://<demo>/mcp/" STOA_MCP_PAT="stoa_pat_..." \
      uv run pytest tests/test_mcp_e2e.py -v
(URL + PAT live in an untracked local notes file outside the repo — NEVER the
repo.) Skip it for changes that can't touch the wire (docs, unrelated UI, a different subsystem).

Client-agnostic manual cross-check (documented, not automated):
    npx @modelcontextprotocol/inspector --cli <url> --transport http \
      --header "Authorization: Bearer $PAT" --method tools/list
"""
from __future__ import annotations

import json
import os
import sys
import uuid

import pytest


def _run_e2e_enabled() -> bool:
    return os.environ.get("RUN_MCP_E2E") == "1"


def _deployed_target() -> tuple[str, str] | None:
    """(url, pat) for the deployed leg, or None if either env var is unset/blank."""
    url = (os.environ.get("STOA_MCP_URL") or "").strip()
    pat = (os.environ.get("STOA_MCP_PAT") or "").strip()
    if url and pat:
        return url, pat
    return None


# --- Shared surface + connectivity/shape helper (used by the stdio + HTTP legs) ---------

def _lean5() -> set[str]:
    """Derive the expected tool surface from the actual server build (single source of truth)."""
    import asyncio
    from stoa.config import Settings
    from stoa.mcp.server import build_mcp_server
    mcp = build_mcp_server(settings=Settings(), session_factory=None, providers=None,
                           with_http_auth=False)
    return {t.name for t in asyncio.run(mcp.list_tools())}


EXPECTED_TOOLS = _lean5()


def _content_json(res) -> dict:
    """Structured tool output as a dict: prefer structuredContent, else parse the first text block.
    Mirrors scripts/smoke/mcp_smoke.sh's _content_json."""
    sc = getattr(res, "structuredContent", None)
    if isinstance(sc, dict):
        return sc
    for block in getattr(res, "content", []) or []:
        txt = getattr(block, "text", None)
        if txt:
            try:
                return json.loads(txt)
            except Exception:
                pass
    return {}


async def _call(session, name, args=None) -> dict:
    res = await session.call_tool(name, args or {})
    if getattr(res, "isError", False):
        txt = ""
        for block in getattr(res, "content", []) or []:
            txt += getattr(block, "text", "") or ""
        return {"__error__": txt or "tool error"}
    return _content_json(res)


async def _assert_lean5_and_ask(session, *, expect_brain_id: str | None = None,
                                ask_brain: str | None = None) -> None:
    """The shared connectivity+shape assertion run over an already-initialized ClientSession.
    Identical across stdio and Streamable-HTTP transports (the whole point of the gate).

    - tools/list == the lean-5 surface.
    - stoa_list_brains returns a well-formed {brains: [...]}; if expect_brain_id is given it must
      appear (Leg A seeds a known brain; Leg B just needs the shape).
    - stoa_ask returns a well-formed object (answer:str + citations:list, no tool error). Content may
      be empty under the `fake` LLM or an empty brain — we assert SHAPE, not correctness.
    """
    listed = await session.list_tools()
    names = {t.name for t in listed.tools}
    assert names == EXPECTED_TOOLS, f"tools/list != lean-5: {sorted(names)}"

    lb = await _call(session, "stoa_list_brains")
    assert "__error__" not in lb, f"stoa_list_brains errored: {lb.get('__error__')}"
    brains = lb.get("brains")
    assert isinstance(brains, list), f"stoa_list_brains shape: {lb}"
    if expect_brain_id is not None:
        ids = {b.get("id") for b in brains}
        assert expect_brain_id in ids, f"seeded brain {expect_brain_id} not visible: {sorted(ids)}"

    # stoa_ask: only meaningful if a brain is visible; if none, we've still proven list+shape.
    if brains:
        args = {"question": "What is in this brain?"}
        if ask_brain is not None:
            args["brain"] = ask_brain
        ask = await _call(session, "stoa_ask", args)
        assert "__error__" not in ask, f"stoa_ask errored: {ask.get('__error__')}"
        assert isinstance(ask.get("answer"), str), f"stoa_ask.answer not a str: {ask}"
        assert isinstance(ask.get("citations"), list), f"stoa_ask.citations not a list: {ask}"
        # The structured sources[] block is always present (may be empty on an empty brain /
        # fake LLM). When non-empty, every stoa_url must be a well-formed INTERNAL https URL —
        # never http (except loopback), never javascript:/data:/file:, and NEVER interpolated into
        # the answer prose. This is the wire-level proof of the deep-link contract (D9).
        srcs = ask.get("sources")
        assert isinstance(srcs, list), f"stoa_ask.sources not a list: {ask}"
        for s in srcs:
            url = s.get("stoa_url", "")
            if url:
                _assert_wire_stoa_url(url, answer=ask.get("answer", ""))
        # A requested trace comes back structured + free of raw chunk text.
        ask_t = await _call(session, "stoa_ask", {**args, "include_trace": True})
        tr = ask_t.get("trace")
        if tr is not None:
            assert isinstance(tr.get("stages"), list), f"trace.stages not a list: {tr}"
            assert "seed_chunk_texts" not in tr, "trace leaked raw chunk texts"


def _assert_wire_stoa_url(url: str, *, answer: str) -> None:
    """A returned stoa_url must be a well-formed internal https deep-link (the deep-link contract), and
    must NOT be woven into the answer prose (structured-only). loopback http is allowed for local dev."""
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    assert parts.scheme in ("https", "http"), f"bad scheme in stoa_url: {url}"
    if parts.scheme == "http":
        assert (parts.hostname or "") in ("localhost", "127.0.0.1", "::1"), \
            f"non-loopback http stoa_url: {url}"
    assert "/brains/" in parts.path and "/sources/" in parts.path, f"unexpected stoa_url path: {url}"
    assert not any(bad in url.lower() for bad in ("javascript:", "data:", "file:", "vbscript:")), url
    assert url not in (answer or ""), "stoa_url leaked into the answer prose (must be structured-only)"


# --- Always-run gate unit tests: prove the self-skip predicate is trustworthy (no DB/LLM/net) -----

def test_gate_disabled_by_default(monkeypatch):
    # With RUN_MCP_E2E unset, the gate is OFF — the expensive legs must not run.
    monkeypatch.delenv("RUN_MCP_E2E", raising=False)
    assert _run_e2e_enabled() is False


def test_gate_enabled_only_by_exact_1(monkeypatch):
    monkeypatch.setenv("RUN_MCP_E2E", "1")
    assert _run_e2e_enabled() is True
    monkeypatch.setenv("RUN_MCP_E2E", "true")   # only "1" enables (mirrors RUN_EVAL)
    assert _run_e2e_enabled() is False


def test_deployed_target_requires_both_url_and_pat(monkeypatch):
    monkeypatch.delenv("STOA_MCP_URL", raising=False)
    monkeypatch.delenv("STOA_MCP_PAT", raising=False)
    assert _deployed_target() is None
    monkeypatch.setenv("STOA_MCP_URL", "https://demo.example/mcp/")
    assert _deployed_target() is None           # PAT still missing → no leg
    monkeypatch.setenv("STOA_MCP_PAT", "stoa_pat_x")
    assert _deployed_target() == ("https://demo.example/mcp/", "stoa_pat_x")


def test_deployed_target_ignores_blank_whitespace(monkeypatch):
    monkeypatch.setenv("STOA_MCP_URL", "  ")
    monkeypatch.setenv("STOA_MCP_PAT", "  ")
    assert _deployed_target() is None


def test_expected_tools_matches_real_surface():
    # EXPECTED_TOOLS must be DERIVED from what the server actually exposes, so a tool add/remove
    # can't leave a stale duplicate literal. Cross-check against a freshly built server.
    import asyncio
    from stoa.config import Settings
    from stoa.mcp.server import build_mcp_server
    from tests.test_mcp_e2e import EXPECTED_TOOLS  # the module under test

    mcp = build_mcp_server(settings=Settings(), session_factory=None, providers=None,
                           with_http_auth=False)
    live = {t.name for t in asyncio.run(mcp.list_tools())}
    assert EXPECTED_TOOLS == live
    assert EXPECTED_TOOLS == {
        "stoa_ask", "stoa_list_brains", "stoa_lookup_entity",
        "stoa_ingest_document", "stoa_ingest_status",
    }


# --- Leg A: local stdio real-subprocess connectivity -------------------------------------

def _seed_none_mode_brain(pg_url: str) -> str:
    """Create a throwaway brain owned by the none-mode implicit owner (owner_id=None) in the TEST DB.
    Returns the brain id (str). Never touches the runtime `stoa` DB — pg_url is the test DSN."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session, sessionmaker
    from stoa.models import Base
    from stoa.repository import create_brain

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    with factory() as s:
        brain = create_brain(s, name=f"e2e-stdio-{uuid.uuid4().hex[:8]}",
                             description="throwaway stdio brain", owner_id=None)
        s.commit()
        bid = str(brain.id)
    engine.dispose()
    return bid


def _drop_brain(pg_url: str, brain_id: str) -> None:
    from sqlalchemy import create_engine, delete
    from sqlalchemy.orm import Session, sessionmaker
    from stoa.models import Brain
    engine = create_engine(pg_url, future=True)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    try:
        with factory() as s:
            s.execute(delete(Brain).where(Brain.id == uuid.UUID(brain_id)))
            s.commit()
    finally:
        engine.dispose()


async def _stdio_leg_flow(pg_url: str, brain_id: str) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = dict(os.environ)
    env.update({
        "STOA_LLM_PROVIDER": "fake",
        "STOA_DATABASE_URL": pg_url,
        "STOA_AUTH_MODE": "none",
    })
    params = StdioServerParameters(command=sys.executable, args=["-m", "stoa.mcp"], env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            await _assert_lean5_and_ask(session, expect_brain_id=brain_id, ask_brain=brain_id)


def test_local_stdio_connectivity(pg_url):
    # Leg A: gated on RUN_MCP_E2E; pg_url self-skips when no Postgres is reachable. Sync test that
    # drives the async MCP client via asyncio.run (the suite's convention — no async framework).
    if not _run_e2e_enabled():
        pytest.skip("set RUN_MCP_E2E=1 to run the MCP e2e connectivity gate")
    import asyncio
    brain_id = _seed_none_mode_brain(pg_url)
    try:
        # Bounded so a hung/unresponsive spawned server fails loud instead of wedging the suite
        # (fake LLM + local DB → seconds; 60s is generous). The timeout cancels the flow, unwinding
        # the stdio_client context manager and terminating the subprocess.
        asyncio.run(asyncio.wait_for(_stdio_leg_flow(pg_url, brain_id), timeout=60))
    finally:
        _drop_brain(pg_url, brain_id)


# --- Leg B: deployed Streamable-HTTP real-network connectivity ----------------------------

async def _deployed_leg_flow(url: str, pat: str, ask_brain: str | None) -> None:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    headers = {"Authorization": f"Bearer {pat}"}
    async with streamablehttp_client(url, headers=headers) as (read, write, _get_sid):
        async with ClientSession(read, write) as session:
            await session.initialize()          # was 421 before the hotfix — reaching here proves it
            await _assert_lean5_and_ask(session, ask_brain=ask_brain)


def test_deployed_endpoint_connectivity():
    # Leg B: the real-network 421 regression proof. Runs only when RUN_MCP_E2E=1 AND both
    # STOA_MCP_URL + STOA_MCP_PAT are set (else skip — a dev without deploy creds still ran Leg A).
    # Sync test driving the async client via asyncio.run (suite convention).
    if not _run_e2e_enabled():
        pytest.skip("set RUN_MCP_E2E=1 to run the MCP e2e connectivity gate")
    target = _deployed_target()
    if target is None:
        pytest.skip("set STOA_MCP_URL (the /mcp/ URL) + STOA_MCP_PAT for the deployed leg")
    url, pat = target
    # Optional brain to ask (determinism when the PAT sees several); else the sole-visible default.
    ask_brain = (os.environ.get("STOA_MCP_BRAIN") or "").strip() or None
    import asyncio
    # Bounded so a network blip / unreachable endpoint fails loud instead of wedging the run
    # (a real remote round-trip over CloudFront is a few seconds; 60s is generous headroom).
    asyncio.run(asyncio.wait_for(_deployed_leg_flow(url, pat, ask_brain), timeout=60))
