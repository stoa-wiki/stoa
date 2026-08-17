"""Each write-job runner runs on the RESOLVED provider (the job's tenant's BYO key when a resolver is installed; the
passed provider unchanged self-host). A keyless resolver raise becomes a clean job error (never silent-
pending). Covers run_analyze_job + run_commit_job + run_reanalyze_job [F2]."""
import uuid
import pytest
from stoa.ingest import runner
from stoa.providers.errors import ProviderConfigError


@pytest.fixture(autouse=True)
def _clear_seam():
    runner.set_write_job_llm_resolver(None)
    yield
    runner.set_write_job_llm_resolver(None)


def _stub_rwr_run_work_once(monkeypatch):
    """run_with_retry stubbed to run `work` once (no DB), skipping after_commit/_mark_done."""
    def _fake_rwr(session_factory, settings, job_id, work, *, resumable, brain_id,
                  after_commit=None, _sleep=None):
        work(object(), object(), None)
    monkeypatch.setattr(runner, "run_with_retry", _fake_rwr)


def test_analyze_default_runs_on_the_passed_provider(monkeypatch):
    """Byte-identical self-host: seam unset → ingest runs on exactly the provider passed to run_analyze_job."""
    boot, cap = object(), {}
    monkeypatch.setattr(runner, "ingest", lambda **kw: cap.update(kw) or None)
    _stub_rwr_run_work_once(monkeypatch)
    runner.run_analyze_job(session_factory=object(), settings=object(), storage=object(),
                           converter=object(), llm=boot, job_id=uuid.uuid4(), brain_id=uuid.uuid4(),
                           filename="f.md", raw_bytes=b"x", context_note="", denoise=True, mode="auto")
    assert cap["llm"] is boot


def test_analyze_installed_resolver_swaps_the_provider(monkeypatch):
    boot, resolved, cap = object(), object(), {}
    monkeypatch.setattr(runner, "ingest", lambda **kw: cap.update(kw) or None)
    monkeypatch.setattr(runner, "_resolve_write_job_llm", lambda **kw: resolved)
    _stub_rwr_run_work_once(monkeypatch)
    runner.run_analyze_job(session_factory=object(), settings=object(), storage=object(),
                           converter=object(), llm=boot, job_id=uuid.uuid4(), brain_id=uuid.uuid4(),
                           filename="f.md", raw_bytes=b"x", context_note="", denoise=True, mode="auto")
    assert cap["llm"] is resolved


def test_commit_uses_the_resolved_provider(monkeypatch):
    """[F2] run_commit_job (where ALL embeddings run) uses the resolved owner provider, not the caller's."""
    resolved, cap = object(), {}
    monkeypatch.setattr(runner, "commit_staged", lambda **kw: cap.update(kw) or None)
    monkeypatch.setattr(runner, "_resolve_write_job_llm", lambda **kw: resolved)
    _stub_rwr_run_work_once(monkeypatch)
    runner.run_commit_job(session_factory=object(), settings=object(), storage=object(), llm=object(),
                          job_id=uuid.uuid4(), source_id=uuid.uuid4(), exclude_entities=None,
                          exclude_claims=None, brain_id=uuid.uuid4())
    assert cap["llm"] is resolved


def test_reanalyze_uses_the_resolved_provider(monkeypatch):
    """[F2] run_reanalyze_job uses the resolved owner provider."""
    resolved, cap = object(), {}
    monkeypatch.setattr(runner, "reanalyze_staged", lambda **kw: cap.update(kw) or None)
    monkeypatch.setattr(runner, "_resolve_write_job_llm", lambda **kw: resolved)
    _stub_rwr_run_work_once(monkeypatch)
    runner.run_reanalyze_job(session_factory=object(), settings=object(), llm=object(),
                             job_id=uuid.uuid4(), source_id=uuid.uuid4(), instructions="x",
                             brain_id=uuid.uuid4())
    assert cap["llm"] is resolved


def test_keyless_resolver_writes_a_clean_job_error_not_silent_pending(monkeypatch):
    """A keyless tenant (resolver raises ProviderError) at worker time → a clean job error via
    DbProgressReporter, and run_with_retry is NEVER entered (no claim, no silent-pending)."""
    errors, entered = [], []
    monkeypatch.setattr(runner, "_resolve_write_job_llm",
                        lambda **kw: (_ for _ in ()).throw(ProviderConfigError("add your key")))
    monkeypatch.setattr(runner, "_resolve_job_tenant", lambda **kw: uuid.uuid4())

    class _Reporter:
        def __init__(self, *a, **kw): pass
        def error(self, msg): errors.append(msg)

    monkeypatch.setattr(runner, "DbProgressReporter", _Reporter)
    monkeypatch.setattr(runner, "run_with_retry", lambda *a, **kw: entered.append(True))
    runner.run_analyze_job(session_factory=object(), settings=object(), storage=object(),
                           converter=object(), llm=object(), job_id=uuid.uuid4(), brain_id=uuid.uuid4(),
                           filename="f.md", raw_bytes=b"x", context_note="", denoise=True, mode="auto")
    assert errors == ["add your key"] and entered == []  # clean error, retry-driver never entered


# ---------------------------------------------------------------------------------------------------
# Task 4: synchronous keyless reject at the MCP ingest request boundary (no job queued, no bytes written).
# ---------------------------------------------------------------------------------------------------


class _FakeSession:
    """A no-op session supporting the session_scope contract (so the REAL _resolve_write_job_llm path —
    session_scope + tenant_scope + the installed resolver — runs without a real DB)."""
    def commit(self): pass
    def rollback(self): pass
    def close(self): pass


class _SpyStorage:
    def __init__(self):
        self.put_calls = []

    def put(self, key, data):
        self.put_calls.append((key, data))
        return key


class _S:
    ingest_max_attempts = 3
    mcp_max_file_mb = 25
    auth_public_origin = ""


def _stub_brain(name="research"):
    class _B:
        id = uuid.uuid4()
        auto_write = True
    _B.name = name
    return _B


def test_keyless_ingest_is_rejected_synchronously_no_job_no_bytes(monkeypatch):
    """Crux: a keyless tenant's stoa_ingest_document(content=...) is refused at REQUEST time — an
    MCPToolError with the nudge, storage.put NEVER called, no job queued. The installed write-job resolver
    raises a ProviderConfigError; the synchronous pre-flight in _dispatch_ingest surfaces it as an
    MCPToolError BEFORE storage.put / _create_job."""
    from stoa.mcp import tools
    from stoa.mcp.errors import MCPToolError
    from stoa.providers.errors import ProviderConfigError

    b = _stub_brain()
    monkeypatch.setattr("stoa.mcp.brains.resolve_brain", lambda *a, **k: b)
    monkeypatch.setattr("stoa.auth.deps.authorize_brain", lambda *a, **k: None)
    created_jobs = []
    monkeypatch.setattr("stoa.api.routes.ingest._create_job",
                        lambda *a, **k: created_jobs.append(True) or uuid.uuid4())

    runner.set_write_job_llm_resolver(
        lambda s, tenant, default: (_ for _ in ()).throw(
            ProviderConfigError("hosted MCP requires a workspace with your own model key")))
    try:
        storage = _SpyStorage()
        providers = {"storage": storage, "llm": object(), "converter": object()}
        with pytest.raises(MCPToolError) as ei:
            tools.ingest_document_tool(
                session=None, settings=_S(), providers=providers,
                session_factory=lambda: _FakeSession(), ident=object(), content="a new doc",
                file_uri=None, path=None, title=None, brain="research", source_note=None,
                request=object())
        assert "your own model key" in str(ei.value)
        assert storage.put_calls == []       # rejected BEFORE storage.put
        assert created_jobs == []            # no job queued
    finally:
        runner.set_write_job_llm_resolver(None)
