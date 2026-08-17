import pytest


def test_mcp_max_file_mb_default():
    from stoa.config import Settings
    s = Settings()
    assert s.mcp_max_file_mb == 25


def test_current_topology_is_local_without_request_context():
    from stoa.mcp.ingest_io import current_topology
    assert current_topology() == "local"


def test_current_topology_is_remote_with_http_request():
    from mcp.server.lowlevel.server import request_ctx
    from stoa.mcp.ingest_io import current_topology

    class _Ctx:
        request = object()  # non-None ⇒ HTTP transport
    token = request_ctx.set(_Ctx())  # type: ignore[arg-type]
    try:
        assert current_topology() == "remote"
    finally:
        request_ctx.reset(token)


def test_current_topology_local_when_request_is_none():
    from mcp.server.lowlevel.server import request_ctx
    from stoa.mcp.ingest_io import current_topology

    class _Ctx:
        request = None
    token = request_ctx.set(_Ctx())  # type: ignore[arg-type]
    try:
        assert current_topology() == "local"
    finally:
        request_ctx.reset(token)


def test_upload_instruction_leads_with_magic_link_and_attach_no_token():
    # Remote path (re-evaluated from the live Amazon Quick test): the response must
    # be CREDENTIAL-FREE. It leads with the one-click magic link (browser-session auth, zero secret)
    # + an attach-to-chat fallback — and NEVER instructs the agent to wield a bearer token (which
    # would sprawl the PAT into the agent's command/transcript/logs, esp. on hosted clients like Quick).
    from stoa.mcp.ingest_io import build_upload_instruction
    inst = build_upload_instruction(
        public_origin="https://demo.example", brain_id="11111111-1111-1111-1111-111111111111",
        brain_name="research", path="/Users/me/report.pdf")
    assert inst.status == "upload_required"
    assert inst.brain == "research"
    assert inst.magic_link == "https://demo.example/brains/11111111-1111-1111-1111-111111111111/ingest"
    assert inst.magic_link in inst.message
    assert "report.pdf" in inst.message
    assert "attach" in inst.message.lower()          # the fallback is present


def test_upload_instruction_message_carries_no_token_or_bearer():
    # REGRESSION + the security posture (caught live via Amazon Quick): NO bearer/token
    # instruction anywhere in the caller-facing message — no "Authorization", no "Bearer", no PAT.
    # (The old "POST with Authorization: Bearer <your PAT>" line both leaked the secret into agent
    # transcripts AND had its <your PAT> placeholder eaten by the output sanitizer → an empty Bearer.
    # We removed the whole token-bearing path; the credential-free magic link is the way.)
    from stoa.mcp.ingest_io import build_upload_instruction
    inst = build_upload_instruction(
        public_origin="https://demo.example", brain_id="b", brain_name="x", path="/f.pdf")
    low = inst.message.lower()
    assert "bearer" not in low, f"message must not instruct a bearer token: {inst.message!r}"
    assert "authorization" not in low, f"message must not reference an Authorization header: {inst.message!r}"
    assert "stoa_pat_" not in inst.message and "your pat" not in low
    assert inst.magic_link in inst.message
    assert "attach" in inst.message.lower()


def test_upload_instruction_without_public_origin_still_actionable():
    from stoa.mcp.ingest_io import build_upload_instruction
    inst = build_upload_instruction(public_origin="", brain_id="b", brain_name="x", path="/f.pdf")
    assert "None" not in inst.upload_url and "None" not in inst.magic_link
    assert "/api/brains/b/sources" in inst.upload_url


def test_resolve_local_path_unresolvable_user_raises_mcptoolerror():
    # Red-team V1: Path.expanduser() raises a raw RuntimeError for a "~nouser/…" path it can't
    # resolve. That must be caught and surfaced as an actionable MCPToolError (the "no raw traceback
    # at a boundary" resiliency rule), not escape as a bare RuntimeError.
    from stoa.mcp.ingest_io import resolve_local_file
    from stoa.mcp.errors import MCPToolError
    with pytest.raises(MCPToolError):
        resolve_local_file("~nouser_zzz_12345/whatever.txt", max_mb=25)


def test_resolve_local_path_reads_bytes(tmp_path):
    from stoa.mcp.ingest_io import resolve_local_file
    p = tmp_path / "note.txt"
    p.write_bytes(b"hello world")
    raw, fname = resolve_local_file(str(p), max_mb=25)
    assert raw == b"hello world" and fname == "note.txt"


def test_resolve_local_path_missing_raises(tmp_path):
    from stoa.mcp.ingest_io import resolve_local_file
    from stoa.mcp.errors import MCPToolError
    with pytest.raises(MCPToolError) as e:
        resolve_local_file(str(tmp_path / "nope.txt"), max_mb=25)
    assert "no file" in str(e.value).lower()


def test_resolve_local_path_directory_raises(tmp_path):
    from stoa.mcp.ingest_io import resolve_local_file
    from stoa.mcp.errors import MCPToolError
    with pytest.raises(MCPToolError):
        resolve_local_file(str(tmp_path), max_mb=25)


def test_resolve_local_path_empty_raises(tmp_path):
    from stoa.mcp.ingest_io import resolve_local_file
    from stoa.mcp.errors import MCPToolError
    p = tmp_path / "empty.txt"; p.write_bytes(b"")
    with pytest.raises(MCPToolError) as e:
        resolve_local_file(str(p), max_mb=25)
    assert "empty" in str(e.value).lower()


def test_resolve_local_path_oversized_raises(tmp_path):
    from stoa.mcp.ingest_io import resolve_local_file
    from stoa.mcp.errors import MCPToolError
    p = tmp_path / "big.bin"; p.write_bytes(b"x" * (2 * 1024 * 1024))
    with pytest.raises(MCPToolError) as e:
        resolve_local_file(str(p), max_mb=1)   # 2MB file, 1MB cap
    assert "too large" in str(e.value).lower()


def test_dispatch_ingest_uses_preresolved_bytes_and_filename(monkeypatch):
    # When raw_bytes+filename are supplied (the path branch), _dispatch_ingest must use them verbatim
    # (real extension preserved) rather than deriving from content/title.
    import stoa.mcp.tools as tools
    captured = {}

    def _fake_create_job(session_factory, *, brain_id, kind, job_input, max_attempts):
        captured["job_input"] = job_input
        import uuid as _u
        return _u.uuid4()

    monkeypatch.setattr("stoa.api.routes.ingest._create_job", _fake_create_job)
    monkeypatch.setattr("stoa.ingest.runner.run_analyze_job", lambda **k: None)

    class _Store:
        def put(self, key, data): captured["put"] = (key, data); return key
    providers = {"storage": _Store(), "llm": object(), "converter": object()}

    class _S:
        ingest_max_attempts = 3
    import uuid
    tools._dispatch_ingest(session_factory=lambda: None, settings=_S(), providers=providers,
                           brain_id=uuid.uuid4(), content=None, file_uri=None,
                           title=None, source_note=None, mode="review",
                           raw_bytes=b"%PDF-1.4 ...", filename="report.pdf")
    assert captured["job_input"]["filename"] == "report.pdf"        # real extension preserved
    assert captured["put"][1] == b"%PDF-1.4 ..."                     # exact bytes stored


def _stub_brain(name="research"):
    import uuid
    class _B:
        id = uuid.uuid4(); auto_write = False
    _B.name = name
    return _B


def test_ingest_local_path_reads_and_dispatches(monkeypatch, tmp_path):
    import stoa.mcp.tools as tools
    from stoa.mcp import ingest_io
    b = _stub_brain()
    monkeypatch.setattr(ingest_io, "current_topology", lambda: "local")
    monkeypatch.setattr("stoa.mcp.brains.resolve_brain", lambda *a, **k: b)
    monkeypatch.setattr("stoa.auth.deps.authorize_brain", lambda *a, **k: None)
    seen = {}
    def _fake_dispatch(**kw): seen.update(kw); import uuid; return uuid.uuid4()
    monkeypatch.setattr(tools, "_dispatch_ingest", _fake_dispatch)

    p = tmp_path / "report.pdf"; p.write_bytes(b"%PDF-1.4 hi")
    class _S: ingest_max_attempts = 3; mcp_max_file_mb = 25; auth_public_origin = ""
    res = tools.ingest_document_tool(session=None, settings=_S(), providers={"x": 1},
                                     session_factory=lambda: None, ident=object(),
                                     content=None, file_uri=None, path=str(p),
                                     title=None, brain="research", source_note=None, request=object())
    from stoa.mcp.tools import IngestAccepted
    assert isinstance(res, IngestAccepted) and res.review_required is True
    assert seen["raw_bytes"] == b"%PDF-1.4 hi" and seen["filename"] == "report.pdf"


def test_ingest_remote_path_returns_upload_instruction_not_job(monkeypatch):
    import stoa.mcp.tools as tools
    from stoa.mcp import ingest_io
    b = _stub_brain()
    monkeypatch.setattr(ingest_io, "current_topology", lambda: "remote")
    monkeypatch.setattr("stoa.mcp.brains.resolve_brain", lambda *a, **k: b)
    monkeypatch.setattr("stoa.auth.deps.authorize_brain", lambda *a, **k: None)
    monkeypatch.setattr(tools, "_dispatch_ingest",
                        lambda **k: (_ for _ in ()).throw(AssertionError("must not dispatch on remote path")))

    class _S: ingest_max_attempts = 3; mcp_max_file_mb = 25
    _S.auth_public_origin = "https://demo.example"
    res = tools.ingest_document_tool(session=None, settings=_S(), providers={},
                                     session_factory=lambda: None, ident=object(),
                                     content=None, file_uri=None, path="/Users/me/report.pdf",
                                     title=None, brain="research", source_note=None, request=object())
    from stoa.mcp.tools import IngestUploadInstruction
    assert isinstance(res, IngestUploadInstruction)
    assert res.status == "upload_required"
    assert res.magic_link.endswith("/ingest") and "stoa_pat_" not in res.magic_link


def test_ingest_still_requires_some_input():
    import stoa.mcp.tools as tools
    from stoa.mcp.errors import MCPToolError
    import pytest
    class _S: mcp_max_file_mb = 25; auth_public_origin = ""
    with pytest.raises(MCPToolError):
        tools.ingest_document_tool(session=None, settings=_S(), providers={},
                                   session_factory=lambda: None, ident=object(),
                                   content=None, file_uri=None, path=None,
                                   title=None, brain=None, source_note=None, request=object())


def test_ingest_document_is_unstructured_no_wrapped_envelope(caplog):
    # Regression (caught by the real-wire + smoke check): stoa_ingest_document honestly returns
    # ONE OF TWO shapes (IngestAccepted | IngestUploadInstruction), so it's declared
    # structured_output=False. Two things must hold:
    #  (1) build must NOT emit FastMCP's "Cannot create schema"/PydanticUserError (the union-annotation
    #      output-model rebuild that failed when structured output was on), and
    #  (2) the tool must have NO outputSchema → clients read the flat object from the content-text
    #      block, NOT a {"result": {...}} envelope (the envelope broke the smoke script's
    #      review_required/job_id parsing). This keeps the wire shape consistent for consumers.
    import asyncio, logging
    from stoa.config import Settings
    from stoa.mcp.server import build_mcp_server
    with caplog.at_level(logging.INFO):
        mcp = build_mcp_server(settings=Settings(), session_factory=None, providers=None,
                               with_http_auth=False)
        tools_by_name = {t.name: t for t in asyncio.run(mcp.list_tools())}
    assert tools_by_name["stoa_ingest_document"].outputSchema is None, \
        "stoa_ingest_document must be unstructured (no {'result':...} envelope) — its return is a union"
    assert "Cannot create schema" not in caplog.text and "not fully defined" not in caplog.text, \
        f"FastMCP schema-build error leaked into logs: {caplog.text}"


def test_server_tool_signature_accepts_path():
    # The @mcp.tool stoa_ingest_document must accept a `path` kwarg (FastMCP builds the schema from the
    # signature). Introspect the built server's registered tool.
    import asyncio
    from stoa.config import Settings
    from stoa.mcp.server import build_mcp_server
    mcp = build_mcp_server(settings=Settings(), session_factory=None, providers=None,
                           with_http_auth=False)
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    schema = tools["stoa_ingest_document"].inputSchema
    assert "path" in schema.get("properties", {})


def test_remote_upload_message_is_sanitized():
    # The returned free-text must pass through the MCP-boundary sanitizer (defangs the exfil/spoof
    # classes). We assert the builder's output equals the sanitizer applied to itself (idempotent),
    # i.e. the message is already sanitized when it leaves the builder.
    from stoa.mcp.ingest_io import build_upload_instruction
    from stoa.mcp.sanitize import sanitize_text
    inst = build_upload_instruction(public_origin="https://demo.example", brain_id="b",
                                    brain_name="x", path="/f.pdf")
    assert sanitize_text(inst.message) == inst.message   # already sanitized (idempotent)
