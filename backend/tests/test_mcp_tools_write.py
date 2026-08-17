import uuid


def test_ingest_stages_when_auto_write_off(db_session, monkeypatch):
    # auto_write default False → the job is dispatched with mode="review".
    from stoa.mcp import tools
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain
    b = Brain(name="research"); db_session.add(b); db_session.flush()

    captured = {}
    def _fake_dispatch(*, session_factory, settings, providers, brain_id, content, file_uri,
                       title, source_note, mode, raw_bytes=None, filename=None):
        captured["mode"] = mode
        return uuid.uuid4()
    monkeypatch.setattr(tools, "_dispatch_ingest", _fake_dispatch)

    out = tools.ingest_document_tool(session=db_session, settings=None, providers=None,
                                     session_factory=None, ident=resolve_none(),
                                     content="Some text.", file_uri=None, title="t",
                                     brain="research", source_note=None, request=None)
    assert captured["mode"] == "review"
    assert out.review_required is True and out.status == "queued"


def test_ingest_auto_commits_when_toggle_on(db_session, monkeypatch):
    from stoa.mcp import tools
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain
    b = Brain(name="research", auto_write=True); db_session.add(b); db_session.flush()
    captured = {}
    monkeypatch.setattr(tools, "_dispatch_ingest",
                        lambda **kw: captured.setdefault("mode", kw["mode"]) or uuid.uuid4())
    out = tools.ingest_document_tool(session=db_session, settings=None, providers=None,
                                     session_factory=None, ident=resolve_none(),
                                     content="x", file_uri=None, title="t", brain="research",
                                     source_note=None, request=None)
    assert captured["mode"] == "auto" and out.review_required is False


def test_ingest_requires_content_or_file(db_session):
    from stoa.mcp import tools
    from stoa.mcp.errors import MCPToolError
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain
    import pytest
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    with pytest.raises(MCPToolError):
        tools.ingest_document_tool(session=db_session, settings=None, providers=None,
                                   session_factory=None, ident=resolve_none(), content=None,
                                   file_uri=None, title=None, brain="research",
                                   source_note=None, request=None)


def test_ingest_document_tool_callable_without_path_arg(db_session, monkeypatch):
    # Regression: a change inserted `path` into ingest_document_tool's signature as a
    # REQUIRED keyword-only arg, but the body treats it as optional (`if path:`) and the real caller
    # (server.py) always passes it — so a `content`-only call (a valid, documented shape) raised
    # TypeError: missing required argument 'path'. `path` must default to None. Proven by calling the
    # tool with NO `path=` at all: it must dispatch normally, not TypeError.
    import inspect
    from stoa.mcp import tools
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain

    # The contract: `path` is optional in the signature.
    assert inspect.signature(tools.ingest_document_tool).parameters["path"].default is None

    b = Brain(name="research"); db_session.add(b); db_session.flush()
    captured = {}
    def _fake_dispatch(*, session_factory, settings, providers, brain_id, content, file_uri,
                       title, source_note, mode, raw_bytes=None, filename=None):
        captured["mode"] = mode
        return uuid.uuid4()
    monkeypatch.setattr(tools, "_dispatch_ingest", _fake_dispatch)

    # Call WITHOUT path= — the exact shape that regressed.
    out = tools.ingest_document_tool(session=db_session, settings=None, providers=None,
                                     session_factory=None, ident=resolve_none(),
                                     content="Some text.", file_uri=None, title="t",
                                     brain="research", source_note=None, request=None)
    assert out.status == "queued" and captured["mode"] == "review"


def test_ingest_status_error_field_is_sanitized(db_session):
    # The one returned free-text field that previously bypassed the sanitizer chokepoint (F3
    # re-attack #2): IngestStatus.error must go through sanitize_text like every other free-text
    # field, so a markdown-image / control-char in error_detail can't reach the client verbatim.
    from stoa.mcp import tools
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain, IngestJob
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    poisoned = "boom ![](http://attacker.example/?leak=SECRET)\x08\x08bad"
    job = IngestJob(brain_id=b.id, kind="analyze", status="error", error_detail=poisoned)
    db_session.add(job); db_session.flush()

    out = tools.ingest_status_tool(session=db_session, ident=resolve_none(),
                                   job_id=str(job.id), brain="research", request=None)
    assert out.status == "error"
    assert "http://attacker.example/?leak=SECRET" not in out.error, out.error
    assert "![" not in out.error
    assert "\x08" not in out.error
    assert "boom" in out.error and "bad" in out.error   # readable content survives
