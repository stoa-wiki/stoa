"""The MCP ingest tool honors the pre-ingest gate — an installed gate that blocks turns into a
clean MCPToolError, and storage.put is NEVER called (no bytes written past the cap). The default (no gate
installed) leaves the content/file_uri ingest path byte-identical (proven by test_mcp_file_ingest)."""
import uuid

import pytest

from stoa.api import ingest_gate
from stoa.mcp import tools
from stoa.mcp.errors import MCPToolError


@pytest.fixture(autouse=True)
def _clear():
    ingest_gate.set_ingest_gate(None)
    yield
    ingest_gate.set_ingest_gate(None)


class _SpyStorage:
    def __init__(self):
        self.put_calls = []

    def put(self, key, data):
        self.put_calls.append((key, data))
        return key


def _stub_brain(name="research"):
    class _B:
        id = uuid.uuid4()
        auto_write = True
    _B.name = name
    return _B


class _S:
    ingest_max_attempts = 3
    mcp_max_file_mb = 25
    auth_public_origin = ""


def test_blocked_ingest_becomes_mcp_tool_error_and_writes_nothing(monkeypatch):
    """An installed gate that blocks the content= ingest path surfaces as an MCPToolError, and storage.put
    is NEVER reached (the gate fires BEFORE any bytes are written)."""
    b = _stub_brain()
    monkeypatch.setattr("stoa.mcp.brains.resolve_brain", lambda *a, **k: b)
    monkeypatch.setattr("stoa.auth.deps.authorize_brain", lambda *a, **k: None)
    ingest_gate.set_ingest_gate(
        lambda ctx: (_ for _ in ()).throw(ingest_gate.IngestBlocked("Your brain is full.")))

    storage = _SpyStorage()
    providers = {"storage": storage, "llm": object(), "converter": object()}

    with pytest.raises(MCPToolError) as ei:
        tools.ingest_document_tool(
            session=None, settings=_S(), providers=providers, session_factory=lambda: None,
            ident=object(), content="a new doc", file_uri=None, path=None, title=None,
            brain="research", source_note=None, request=object())
    assert "full" in str(ei.value).lower()
    assert storage.put_calls == [], "the gate must block BEFORE storage.put — no bytes written past the cap"


def test_gate_sees_the_incoming_byte_count(monkeypatch):
    """The gate is handed the incoming byte count (so a real gate can measure footprint + cap). Here it
    ALLOWS (records the context) and the dispatch proceeds to storage.put with the same bytes."""
    b = _stub_brain()
    monkeypatch.setattr("stoa.mcp.brains.resolve_brain", lambda *a, **k: b)
    monkeypatch.setattr("stoa.auth.deps.authorize_brain", lambda *a, **k: None)
    # Stub the job-create + the off-thread run so the tool returns without a real pipeline/thread.
    monkeypatch.setattr("stoa.api.routes.ingest._create_job", lambda *a, **k: uuid.uuid4())
    monkeypatch.setattr("stoa.ingest.runner.run_analyze_job", lambda **k: None)

    seen = []
    ingest_gate.set_ingest_gate(lambda ctx: seen.append((ctx.brain_id, ctx.incoming_bytes)))
    storage = _SpyStorage()
    providers = {"storage": storage, "llm": object(), "converter": object()}

    res = tools.ingest_document_tool(
        session=None, settings=_S(), providers=providers, session_factory=lambda: None,
        ident=object(), content="hello", file_uri=None, path=None, title=None,
        brain="research", source_note=None, request=object())
    from stoa.mcp.tools import IngestAccepted
    assert isinstance(res, IngestAccepted)
    assert seen and seen[0][0] == b.id and seen[0][1] == len(b"hello")
    assert storage.put_calls, "an allowed ingest must still write the bytes (byte-identical default path)"
