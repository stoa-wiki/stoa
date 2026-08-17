"""The inert write-job LLM-resolver seam: default returns the provider passed to the write job
(byte-identical self-host); an installed resolver overrides it per-job from the job's tenant. Mirrors the
set_mcp_llm_resolver seam and the set_job_tenant_resolver seam. Covers analyze/commit/reanalyze."""
import uuid
import pytest
from stoa.ingest import runner


@pytest.fixture(autouse=True)
def _clear_seam():
    runner.set_write_job_llm_resolver(None)
    yield
    runner.set_write_job_llm_resolver(None)


def test_default_is_none():
    assert runner.get_write_job_llm_resolver() is None


def test_unset_seam_returns_the_default_provider_without_a_session():
    """Byte-identical self-host: no resolver installed → _resolve_write_job_llm returns the passed provider
    and NEVER touches session_factory (session_factory=None proves no session is opened)."""
    boot = object()
    got = runner._resolve_write_job_llm(session_factory=None, brain_id=uuid.uuid4(), default_llm=boot)
    assert got is boot


def test_installed_resolver_is_consulted_with_tenant_and_default(monkeypatch):
    """An installed resolver receives (session, tenant, default_llm) and its provider is returned. The
    engine resolves the tenant via the SAME _resolve_job_tenant the DB writes use (no drift)."""
    boot, resolved, brain_id, tenant = object(), object(), uuid.uuid4(), uuid.uuid4()
    seen = {}
    monkeypatch.setattr(runner, "_resolve_job_tenant", lambda **kw: tenant)
    monkeypatch.setattr(runner, "session_scope", lambda sf: _nullcm(object()))
    monkeypatch.setattr(runner, "tenant_scope", lambda s, t: _nullcm(None))

    def _resolver(session, t, default_llm):
        seen.update(tenant=t, default=default_llm)
        return resolved

    runner.set_write_job_llm_resolver(_resolver)
    got = runner._resolve_write_job_llm(session_factory=object(), brain_id=brain_id, default_llm=boot)
    assert got is resolved
    assert seen == {"tenant": tenant, "default": boot}


class _nullcm:
    def __init__(self, v): self.v = v
    def __enter__(self): return self.v
    def __exit__(self, *a): return False
