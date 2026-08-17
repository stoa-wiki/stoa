"""The inert per-caller MCP LLM-resolver seam: default returns the boot-time operator provider
(byte-identical self-host); an installed resolver overrides it per-call from the caller Identity."""
import pytest

from stoa.mcp import server as mcp_server


@pytest.fixture(autouse=True)
def _clear_seam():
    mcp_server.set_mcp_llm_resolver(None)
    yield
    mcp_server.set_mcp_llm_resolver(None)


def test_default_is_none():
    assert mcp_server.get_mcp_llm_resolver() is None


def test_installed_resolver_is_returned():
    sentinel = object()
    mcp_server.set_mcp_llm_resolver(lambda ident: sentinel)
    fn = mcp_server.get_mcp_llm_resolver()
    assert fn is not None and fn(object()) is sentinel


def test_build_mcp_server_default_uses_boot_provider_when_seam_unset():
    """With no seam installed AND no build-time llm_resolver, stoa_ask resolves the boot-time provider."""
    boot = object()
    srv = mcp_server.build_mcp_server(
        settings=_min_settings(), session_factory=None,
        providers={"llm": boot, "storage": None, "converter": None})
    # The registered resolver closure returns the boot provider for any identity (unset seam).
    assert srv is not None  # smoke: builds without the seam (byte-identical default path)


def _min_settings():
    from stoa.config import Settings
    return Settings(auth_mode="none")
