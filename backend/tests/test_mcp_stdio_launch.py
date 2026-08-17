"""The stdio launch: auto-detect fills an unset provider and warns loudly on the fake
fallback, without running a real stdio loop (build + run are patched)."""
from __future__ import annotations

from unittest.mock import patch

import stoa.mcp.__main__ as entry


def test_launch_warns_on_fake_fallback(capsys, monkeypatch):
    # Nothing configured → detect returns fake → a loud stderr warning is printed, and the built
    # Settings carries provider "fake".
    for k in ("STOA_LLM_PROVIDER", "AWS_PROFILE", "AWS_ACCESS_KEY_ID", "OPENAI_API_KEY",
              "ANTHROPIC_API_KEY", "STOA_OLLAMA_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("STOA_DATABASE_URL", "postgresql+psycopg://x/y")  # never connected (run patched)

    captured = {}

    def fake_build(*, settings, session_factory, providers):
        captured["provider"] = settings.llm_provider

        class _M:  # noqa: D401 — a stub server whose run() is a no-op
            def run(self, transport):  # noqa: ANN001
                captured["transport"] = transport
        return _M()

    with patch.object(entry, "build_mcp_server", fake_build), \
         patch.object(entry, "make_session_factory", lambda s: None), \
         patch.object(entry, "get_llm", lambda s: None), \
         patch.object(entry, "get_storage", lambda s: None), \
         patch.object(entry, "get_converter", lambda s: None):
        entry.main()

    out, err = capsys.readouterr()
    assert "fake" in err.lower()
    assert out == ""  # stdout is the JSON-RPC channel — nothing but MCP bytes may go there
    assert captured["provider"] == "fake"
    assert captured["transport"] == "stdio"


def test_launch_honors_dotenv_resolved_provider(capsys, monkeypatch):
    # Regression: a provider set in `.env` (a first-class config surface) but NOT in os.environ must
    # be honored, never overridden to `fake` and never warned about. We detect "the user set it" via
    # Settings.model_fields_set (True for env OR .env), so gate on the RESOLVED Settings — not
    # os.environ. Stub Settings so a no-arg build resolves "openai" with llm_provider in fields_set,
    # and assert it is never re-instantiated with an overriding llm_provider= kwarg.
    for k in ("STOA_LLM_PROVIDER", "AWS_PROFILE", "AWS_ACCESS_KEY_ID", "OPENAI_API_KEY",
              "ANTHROPIC_API_KEY", "STOA_OLLAMA_BASE_URL"):
        monkeypatch.delenv(k, raising=False)  # os.environ has NO provider signal → detect would say fake

    calls = []

    class _FakeSettings:
        """Mimics a .env-resolved provider: llm_provider == 'openai', in model_fields_set."""
        def __init__(self, **kwargs):
            calls.append(kwargs)
            self.llm_provider = kwargs.get("llm_provider", "openai")
            # 'set' iff resolved from env/.env (no arg) OR passed explicitly here.
            self.model_fields_set = {"llm_provider"}

    captured = {}

    def fake_build(*, settings, session_factory, providers):
        captured["provider"] = settings.llm_provider

        class _M:
            def run(self, transport):  # noqa: ANN001
                captured["transport"] = transport
        return _M()

    with patch.object(entry, "Settings", _FakeSettings), \
         patch.object(entry, "build_mcp_server", fake_build), \
         patch.object(entry, "make_session_factory", lambda s: None), \
         patch.object(entry, "get_llm", lambda s: None), \
         patch.object(entry, "get_storage", lambda s: None), \
         patch.object(entry, "get_converter", lambda s: None):
        entry.main()

    out, err = capsys.readouterr()
    assert captured["provider"] == "openai"          # the .env choice survives
    assert captured["transport"] == "stdio"
    assert "fake" not in err.lower()                 # never warns over an explicit choice
    assert out == ""
    # Settings must be built once (the no-arg resolve) and NEVER re-instantiated to force a provider.
    assert not any("llm_provider" in c for c in calls), f"Settings was overridden: {calls}"


def test_launch_respects_explicit_provider(capsys, monkeypatch):
    monkeypatch.setenv("STOA_LLM_PROVIDER", "fake")  # explicit → no warning
    monkeypatch.setenv("STOA_DATABASE_URL", "postgresql+psycopg://x/y")

    def fake_build(*, settings, session_factory, providers):
        class _M:
            def run(self, transport):  # noqa: ANN001
                pass
        return _M()

    with patch.object(entry, "build_mcp_server", fake_build), \
         patch.object(entry, "make_session_factory", lambda s: None), \
         patch.object(entry, "get_llm", lambda s: None), \
         patch.object(entry, "get_storage", lambda s: None), \
         patch.object(entry, "get_converter", lambda s: None):
        entry.main()

    err = capsys.readouterr().err
    assert "fake" not in err.lower()  # explicit choice is silent
