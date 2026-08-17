from stoa.providers.llm import FakeLLM as FakeLLMBase


class _RaisingLLM:
    """A provider whose embed() works (so retrieval seeds) but whose stream() raises a typed
    ProviderError — modelling a bad per-brain chat model id reaching litellm. Lets the chat
    routes prove they surface the friendly typed message instead of a raw 500 / generic text."""
    def __init__(self, message="Model bedrock/nope is not available on bedrock. Pick another model."):
        from stoa.providers.errors import ProviderModelNotFoundError
        self._exc = ProviderModelNotFoundError(message)
        self.message = message

    def embed(self, text):
        return [0.0] * 1024

    def for_embedder(self, embed_model_id):
        return self

    def with_task_overrides(self, overrides):
        return self

    def for_task(self, task):
        return self

    def stream(self, prompt):
        raise self._exc
        yield  # pragma: no cover — makes this a generator

    def complete(self, prompt):
        return "".join(self.stream(prompt))

    @property
    def inference_model_id(self):
        return "bedrock/nope"

    @property
    def embedding_model_id(self):
        return "fake-embedding"


class _RecordingLLM:
    """Captures the per-task overrides applied to it (so a test can assert the route threads a
    per-request chat model through to the engine), and returns a scripted answer."""
    def __init__(self):
        self.task_overrides = None
        self._answer = "ok."

    def embed(self, text):
        return [0.0] * 1024

    def for_embedder(self, embed_model_id):
        return self

    def for_task(self, task):
        return self

    def with_task_overrides(self, overrides):
        # record what the chat path asked for; keep returning self so stream() runs
        self.task_overrides = dict(overrides)
        return self

    def stream(self, prompt):
        for w in self._answer.split():
            yield w + " "

    def complete(self, prompt):
        return "".join(self.stream(prompt))

    @property
    def inference_model_id(self):
        return "rec"

    @property
    def embedding_model_id(self):
        return "rec-embed"


def test_ask_applies_per_request_model_as_chat_override(client_db):
    """A `model` in the /ask body is applied as a one-call CHAT override on top of the brain's
    configured chat model — so the user can pick a readily-available model per chat."""
    from stoa.api import deps
    from stoa.providers.models import Task
    rec = _RecordingLLM()
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: rec

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = client_db.post(f"/brains/{b['id']}/ask",
                       json={"question": "hi?", "model": "openai/gpt-5.5"})
    assert r.status_code == 200
    # the chat synthesis provider was scoped to the requested model
    assert rec.task_overrides == {Task.CHAT: "openai/gpt-5.5"}


def test_ask_without_model_applies_no_per_request_override(client_db):
    """Omitting `model` leaves the brain's configured chat model in force (no CHAT override)."""
    from stoa.api import deps
    rec = _RecordingLLM()
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: rec

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": "hi?"})
    assert r.status_code == 200
    # no per-request override applied (brain-scoping may still apply its own, but not from /ask)
    assert rec.task_overrides is None


def test_ask_json_surfaces_provider_error_as_friendly_message_not_500(client_db):
    """A ProviderError from synthesis on the blocking /ask path must return a clean 4xx/5xx with
    the typed, actionable message — not a raw 500 stack trace."""
    from stoa.api import deps
    llm = _RaisingLLM()
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": "anything?"})

    assert r.status_code == 502
    assert r.json()["detail"] == llm.message


def test_ask_stream_error_event_carries_typed_message(client_db):
    """When synthesis fails mid-stream, the SSE error event must carry the typed provider message,
    not the old generic 'generation failed'."""
    from stoa.api import deps
    llm = _RaisingLLM()
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db.stream("POST", f"/brains/{b['id']}/ask/stream",
                          json={"question": "hi?"}) as r:
        assert r.status_code == 200
        body = "".join(chunk for chunk in r.iter_text())

    assert "event: error" in body
    assert llm.message in body
    assert "generation failed" not in body


class _SharedSession:
    """Used as a session_factory in the generator unit test: calling it returns itself (the
    shared test session), commit() flushes (so writes are visible to later queries in the test's
    transaction), and rollback()/close() are no-ops so the session survives session_scope()."""
    def __init__(self, real):
        self._real = real
    def __call__(self):
        return self
    def commit(self):
        self._real.flush()
    def rollback(self):
        pass
    def close(self):
        pass
    def __getattr__(self, name):
        return getattr(self._real, name)


def test_ask_json_answer(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["No data yet."])

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": "anything?"})
    assert r.status_code == 200
    assert "text" in r.json() and "citations" in r.json()


def test_ask_missing_brain_returns_404(client_db):
    missing = "11111111-1111-1111-1111-111111111111"
    r = client_db.post(f"/brains/{missing}/ask", json={"question": "anything?"})
    assert r.status_code == 404


def test_ask_stream_emits_token_events_then_done(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["Hello there answer."])

    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db.stream("POST", f"/brains/{b['id']}/ask/stream",
                          json={"question": "hi?"}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        body = "".join(chunk for chunk in r.iter_text())

    assert body.count("event: token") >= 2          # actually streamed in pieces
    assert "event: done" in body                      # final citations event
    assert "[DONE]" not in body                        # old sentinel is gone


def test_ask_stream_logs_query_event(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    import uuid as _uuid
    from stoa.models import Event
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["An answer."])

    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db.stream("POST", f"/brains/{b['id']}/ask/stream",
                          json={"question": "logged?"}) as r:
        "".join(r.iter_text())   # drain to completion

    s = client_db._stoa_session_factory()
    events = s.query(Event).filter_by(brain_id=_uuid.UUID(b["id"]), kind="query").all()
    s.close()
    assert len(events) == 1


def test_ask_stamps_actor_id_for_authenticated_identity(client_db, monkeypatch):
    # the blocking /ask query Event must be attributed to the acting identity's row id
    # (resolved from current_identity, never a request field). Verified via a direct session query
    # (attribution is in-data; get_log needn't expose it — spec scopes the read API out).
    import uuid as _uuid
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain, Event
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    from stoa.providers.llm import FakeLLM
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["No data yet."])

    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|asker", email="a@x.io", is_owner=True); s.add(me); s.commit()
    b = Brain(name="shared", owner_id=me.id); s.add(b); s.commit()
    bid, my_id = str(b.id), me.id; s.close()

    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|asker", email="a@x.io", is_owner=True, source="oidc")
    r = client_db.post(f"/brains/{bid}/ask", json={"question": "who asked?"})
    assert r.status_code == 200

    s = client_db._stoa_session_factory()
    ev = s.query(Event).filter_by(brain_id=_uuid.UUID(bid), kind="query").one()
    actor = ev.actor_id; s.close()
    assert actor == my_id

    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_ask_stream_stamps_actor_id_for_authenticated_identity(client_db, monkeypatch):
    # the STREAMING path logs record_answer in a fresh DETACHED session (request session is
    # closed by then), so ask_stream must resolve the actor as a PLAIN UUID BEFORE returning the
    # StreamingResponse and thread it through. Proves the detached-session capture is attributed.
    import uuid as _uuid
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain, Event
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    from stoa.providers.llm import FakeLLM
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["An answer."])

    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|streamer", email="st@x.io", is_owner=True); s.add(me); s.commit()
    b = Brain(name="shared", owner_id=me.id); s.add(b); s.commit()
    bid, my_id = str(b.id), me.id; s.close()

    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|streamer", email="st@x.io", is_owner=True, source="oidc")
    with client_db.stream("POST", f"/brains/{bid}/ask/stream",
                          json={"question": "who streamed?"}) as r:
        "".join(r.iter_text())   # drain to completion (record_answer runs in the finally)

    s = client_db._stoa_session_factory()
    ev = s.query(Event).filter_by(brain_id=_uuid.UUID(bid), kind="query").one()
    actor = ev.actor_id; s.close()
    assert actor == my_id

    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_stream_generator_skips_fileback_on_early_close(db_session):
    """Closing the SSE generator mid-stream (client disconnect / Stop) runs record_answer with
    file_back forced off: the query is logged but no answer page is filed."""
    from stoa.providers.llm import FakeLLM
    from stoa.models import Event, Page
    from stoa.repository import create_brain
    from stoa.retrieval.schemas import Retrieval
    from stoa.retrieval.schemas import ContextBlock
    from stoa.api.routes.chat import _ask_event_stream

    brain = create_brain(db_session, name="B"); db_session.flush()
    retrieval = Retrieval(prompt="p", context=ContextBlock(text="", citations=[]), citations=[])

    gen = _ask_event_stream(
        llm=FakeLLM(responses=["one two three four five"]),
        brain_ids=[brain.id], question="q?",
        file_back=True, file_back_title="T",
        session_factory=_SharedSession(db_session), retrieval=retrieval, done_payload={},
    )
    next(gen)        # pull first token, suspend at the yield
    gen.close()      # GeneratorExit -> finally runs record_answer with file_back=False

    assert db_session.query(Event).filter_by(brain_id=brain.id, kind="query").count() == 1
    assert db_session.query(Page).filter_by(brain_id=brain.id).count() == 0


def test_ask_citations_include_brain_id_and_name(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    from stoa.models import Source, Chunk
    import uuid as _uuid
    llm = FakeLLM(responses=["Here is the answer."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "Work"}).json()
    bid = _uuid.UUID(b["id"])
    # Seed one retrievable, embedded chunk so retrieval yields a citation.
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="notes.txt", storage_uri="file://x")
    s.add(src); s.flush()
    fact = "Alice joined Acme in 2020"
    s.add(Chunk(brain_id=bid, source_id=src.id, text=fact, ordinal=0, embedding=llm.embed(fact)))
    s.commit(); s.close()

    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": fact})
    assert r.status_code == 200
    cites = r.json()["citations"]
    assert cites, "expected citations from the seeded chunk"
    assert all(c["brain_id"] == b["id"] for c in cites)
    assert all(c["brain_name"] == "Work" for c in cites)


def _seed_retrievable_chunk(client_db, llm, brain_name="Work", title="notes.txt",
                            fact="Alice joined Acme in 2020"):
    import uuid as _uuid
    from stoa.models import Source, Chunk
    b = client_db.post("/brains", json={"name": brain_name}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title=title, storage_uri="file://x", status="ingested")
    s.add(src); s.flush()
    s.add(Chunk(brain_id=bid, source_id=src.id, text=fact, ordinal=0, embedding=llm.embed(fact)))
    s.commit(); sid = str(src.id); s.close()
    return b, sid, fact


def test_ask_returns_sources_with_deeplink(client_db, monkeypatch):
    # the /ask response carries a structured sources[] with a server-built stoa_url.
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    monkeypatch.setattr(deps._settings, "auth_public_origin", "https://stoa.example.com")
    llm = FakeLLM(responses=["Alice joined Acme [1]."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)

    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": fact})
    assert r.status_code == 200
    body = r.json()
    assert "sources" in body and body["sources"], "expected structured sources[]"
    s0 = body["sources"][0]
    assert s0["source_id"] == sid
    assert s0["stoa_url"] == f"https://stoa.example.com/brains/{b['id']}/sources/{sid}#passage-0"
    assert s0["n"] == [1]
    # the deep-link is NOT interpolated into the answer prose.
    assert "stoa.example.com" not in body["text"]


def test_ask_trace_gated_by_include_trace(client_db, monkeypatch):
    # trace absent by default, present when include_trace=True.
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    llm = FakeLLM(responses=["ans [1]."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)

    r1 = client_db.post(f"/brains/{b['id']}/ask", json={"question": fact})
    assert r1.json()["trace"] is None

    r2 = client_db.post(f"/brains/{b['id']}/ask", json={"question": fact, "include_trace": True})
    trace = r2.json()["trace"]
    assert trace is not None and trace["stages"]
    assert sid in trace["context_source_ids"]
    # the internal eval-only key is never the REST field name (round-4 renamed the exposed content
    # to `chunks`; the raw `seed_chunk_texts` list stays eval-internal).
    assert "seed_chunk_texts" not in trace


def test_ask_trace_exposes_real_retrieved_content(client_db, monkeypatch):
    # round-4: the trace now carries the ACTUAL retrieved chunk text (not just stage labels), so the
    # "how stoa found this" UI can show what stoa read. Visibility-scoped (same retrieval as the answer).
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    llm = FakeLLM(responses=["ans [1]."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)

    trace = client_db.post(f"/brains/{b['id']}/ask",
                           json={"question": fact, "include_trace": True}).json()["trace"]
    assert "chunks" in trace and trace["chunks"], "trace should expose real retrieved chunks"
    assert any(fact in c["text"] for c in trace["chunks"]), "chunk text should be the real content"
    assert "concepts" in trace   # present (may be empty when the walk touched no graph nodes)


def test_ask_trace_carries_scores_funnel_and_models(client_db, monkeypatch):
    # the richer provenance: per-passage score, per-stage candidate→kept funnel, and the models used
    # all serialize through the REST /ask surface.
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    llm = FakeLLM(responses=["ans [1]."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)

    trace = client_db.post(f"/brains/{b['id']}/ask",
                           json={"question": fact, "include_trace": True}).json()["trace"]
    # per-passage relevance score on each chunk (a real number).
    assert trace["chunks"] and all(isinstance(c["score"], (int, float)) for c in trace["chunks"])
    # the fuse stage records the funnel (candidates in → selected kept).
    fuse = next(st for st in trace["stages"] if st["name"] == "fuse")
    assert fuse["candidates"] is not None and fuse["selected"] is not None
    assert fuse["candidates"] >= fuse["selected"] >= 1
    # the models that derived the answer: embed + chat (no reranker configured on this brain).
    assert trace["models"] and trace["models"]["embed"] and trace["models"]["chat"]


def test_ask_gap_note_thin_single_source(client_db, monkeypatch):
    # a single-source answer surfaces the thin-coverage gap-note.
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    llm = FakeLLM(responses=["ans [1]."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)

    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": fact})
    assert "single source" in r.json()["gap_note"].lower()


def test_ask_stream_done_event_carries_sources_and_gap_note(client_db, monkeypatch):
    import json as _json
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    monkeypatch.setattr(deps._settings, "auth_public_origin", "https://stoa.example.com")
    llm = FakeLLM(responses=["Streamed [1]."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)

    with client_db.stream("POST", f"/brains/{b['id']}/ask/stream",
                          json={"question": fact, "include_trace": True}) as r:
        assert r.status_code == 200
        body = "".join(chunk for chunk in r.iter_text())
    done_line = next(ln for block in body.split("\n\n") if "event: done" in block
                     for ln in block.splitlines() if ln.startswith("data: "))
    payload = _json.loads(done_line[len("data: "):])
    assert payload["sources"] and payload["sources"][0]["source_id"] == sid
    assert payload["sources"][0]["stoa_url"].startswith("https://stoa.example.com/brains/")
    assert "gap_note" in payload
    assert payload["trace"] is not None and payload["trace"]["stages"]


def test_ask_stream_done_event_carries_brain_id_and_name(client_db):
    # the SSE `done` payload is a hand-built dict (not CitationOut), so it needs its own
    # coverage that brain_id + brain_name ride the stream — the /ask JSON test above doesn't cover it.
    import json as _json
    import uuid as _uuid
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    from stoa.models import Source, Chunk
    llm = FakeLLM(responses=["Streamed answer."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "Work"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="notes.txt", storage_uri="file://x")
    s.add(src); s.flush()
    fact = "Alice joined Acme in 2020"
    s.add(Chunk(brain_id=bid, source_id=src.id, text=fact, ordinal=0, embedding=llm.embed(fact)))
    s.commit(); s.close()

    with client_db.stream("POST", f"/brains/{b['id']}/ask/stream", json={"question": fact}) as r:
        assert r.status_code == 200
        body = "".join(chunk for chunk in r.iter_text())

    # Parse the `done` SSE event's JSON payload and assert the new fields are present + correct.
    done_line = next(ln for block in body.split("\n\n") if "event: done" in block
                     for ln in block.splitlines() if ln.startswith("data: "))
    payload = _json.loads(done_line[len("data: "):])
    cites = payload["citations"]
    assert cites, "expected citations in the done event from the seeded chunk"
    assert all(c["brain_id"] == b["id"] for c in cites)
    assert all(c["brain_name"] == "Work" for c in cites)


# =====================================================================================
# /ask accepts an optional conversation_id: persists the turns as durable
# Message rows and regenerates the bounded working-context scratchpad, with the GROUNDING
# FIREWALL intact (conversation state frames the QUESTION only; cited answers come ONLY
# from the brain — working_context never enters the citable --- CONTEXT --- block).
# =====================================================================================

class _CaptureLLM(FakeLLMBase):
    """FakeLLM that records every prompt it saw — synthesis via stream(), working-context regen
    via complete() (FakeLLM.complete drains stream(), so those land in stream_prompts too). Lets a
    test inspect the framed question that reached synthesis + prove the firewall on the real flow."""

    def __init__(self, responses):
        super().__init__(responses=responses)
        self.stream_prompts: list[str] = []

    def stream(self, prompt: str):
        self.stream_prompts.append(prompt)
        yield from super().stream(prompt)


class _WcBoomLLM(FakeLLMBase):
    """Synthesis (stream) works, but complete() — which build_working_context uses — raises. Proves
    the persist+regen is fail-open: the answer still returns and the turns still persist."""

    def complete(self, prompt: str) -> str:
        raise RuntimeError("working-context model unreachable")


def _make_conversation(client_db, brain_id, *, owner_id=None, working_context="", title="T"):
    """Insert a Conversation row directly (there is no create endpoint) and return its
    id as a string. brain_id is a uuid str; owner_id None = none-mode (byte-identical single-user)."""
    import uuid as _uuid
    from stoa.models import Conversation
    s = client_db._stoa_session_factory()
    conv = Conversation(brain_id=_uuid.UUID(brain_id), owner_id=owner_id,
                        working_context=working_context, title=title)
    s.add(conv); s.commit()
    cid = str(conv.id); s.close()
    return cid


def _messages_for(client_db, conversation_id):
    import uuid as _uuid
    from sqlalchemy import select as _select
    from stoa.models import Message
    s = client_db._stoa_session_factory()
    rows = s.execute(_select(Message).where(
        Message.conversation_id == _uuid.UUID(conversation_id)).order_by(
        Message.created_at.asc(), Message.role.desc())).scalars().all()
    out = [(m.role, m.text) for m in rows]
    s.close()
    return out


def _conversation(client_db, conversation_id):
    import uuid as _uuid
    from stoa.models import Conversation
    s = client_db._stoa_session_factory()
    conv = s.get(Conversation, _uuid.UUID(conversation_id))
    wc, updated = (conv.working_context, conv.updated_at) if conv else (None, None)
    s.close()
    return wc, updated


def _message_rows_for(client_db, conversation_id):
    """(role, text, sources) per turn, oldest-first — for asserting persisted provenance."""
    import uuid as _uuid
    from sqlalchemy import select as _select
    from stoa.models import Message
    s = client_db._stoa_session_factory()
    rows = s.execute(_select(Message).where(
        Message.conversation_id == _uuid.UUID(conversation_id)).order_by(
        Message.created_at.asc(), Message.role.desc())).scalars().all()
    out = [(m.role, m.text, m.sources) for m in rows]
    s.close()
    return out


def _conversation_title(client_db, conversation_id):
    import uuid as _uuid
    from stoa.models import Conversation
    s = client_db._stoa_session_factory()
    conv = s.get(Conversation, _uuid.UUID(conversation_id))
    title = conv.title if conv else None
    s.close()
    return title


class _TitleLLM(FakeLLMBase):
    """Streams a fixed answer (synthesis) + a fixed working_context, but returns a KNOWN title for
    the one-time thread-title prompt (detected by its 'for a chat sidebar' marker). Counts title
    calls so a test can prove the summary is generated ONCE (never on later turns)."""

    def __init__(self, *, answer, title):
        super().__init__(responses=[answer])
        self._title = title
        self.title_calls = 0

    def complete(self, prompt: str) -> str:
        if "for a chat sidebar" in prompt:
            self.title_calls += 1
            return self._title
        return super().complete(prompt)   # working_context regen: drains stream() → the answer


class _TitleBoomLLM(FakeLLMBase):
    """Synthesis (stream) + working_context (non-title complete) work, but the thread-title call
    raises — proves the title path is fail-open (title stays provisional, the turn still persists)."""

    def __init__(self, *, answer):
        super().__init__(responses=[answer])

    def complete(self, prompt: str) -> str:
        if "for a chat sidebar" in prompt:
            raise RuntimeError("title model unreachable")
        return super().complete(prompt)


def test_ask_without_conversation_id_is_byte_identical_no_messages(client_db):
    """Critical back-compat: omitting conversation_id changes NOTHING — same answer/citations, ZERO
    Message rows written, and no conversation touched. The prompt that reaches synthesis is the raw
    question, unframed."""
    from stoa.api import deps
    from stoa.models import Message
    llm = _CaptureLLM(responses=["No data yet."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": "anything?"})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "No data yet."
    # No conversation → no persistence anywhere.
    s = client_db._stoa_session_factory()
    assert s.query(Message).count() == 0
    s.close()
    # The synthesis prompt carries the raw question, NOT a conversation-framing wrapper.
    assert any("anything?" in p for p in llm.stream_prompts)
    assert all("Conversation so far" not in p for p in llm.stream_prompts)


def test_ask_with_conversation_id_persists_both_turns_and_regenerates_context(client_db):
    """A valid conversation_id → 2 Message rows (user=raw question, assistant=answer text), a
    non-empty regenerated working_context, and a 2nd ask that carries the prior context INTO the
    framed question that reaches synthesis."""
    from stoa.api import deps
    # [answer#1, wc-summary#1, answer#2, wc-summary#2] (FakeLLM cycles by modulo).
    llm = _CaptureLLM(responses=["Acme is a company.", "Current focus: Acme. 'it' = Acme."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"])

    r1 = client_db.post(f"/brains/{b['id']}/ask",
                        json={"question": "Tell me about Acme.", "conversation_id": cid})
    assert r1.status_code == 200
    assert r1.json()["text"] == "Acme is a company."

    turns = _messages_for(client_db, cid)
    assert turns == [("user", "Tell me about Acme."), ("assistant", "Acme is a company.")]
    wc1, _ = _conversation(client_db, cid)
    assert wc1 and wc1.strip(), "working_context should be regenerated (non-empty) after a turn"

    # A 2nd ask on the SAME conversation frames the question with the prior working_context.
    llm.stream_prompts.clear()
    r2 = client_db.post(f"/brains/{b['id']}/ask",
                        json={"question": "What about it?", "conversation_id": cid})
    assert r2.status_code == 200
    # The prior working_context reached synthesis via the framed QUESTION (reference-resolution).
    assert any(wc1 in p for p in llm.stream_prompts), \
        "the 2nd ask must carry the prior working_context into the framed question"
    assert any("What about it?" in p for p in llm.stream_prompts)
    # Four turns now persisted (two per ask).
    assert len(_messages_for(client_db, cid)) == 4


def test_ask_conversation_firewall_working_context_never_enters_citable_context(client_db):
    """GROUNDING FIREWALL on the REAL /ask flow: the working_context frames the QUESTION only — it
    must NEVER appear inside the numbered/citable --- CONTEXT --- block the answer cites from."""
    from stoa.api import deps
    llm = _CaptureLLM(responses=["ans [1].", "regen wc"])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)
    forbidden = "FORBIDDEN_WC_SENTINEL prior turn discussed rockets"
    cid = _make_conversation(client_db, b["id"], working_context=forbidden)

    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": fact, "conversation_id": cid})
    assert r.status_code == 200
    # Find the synthesis prompt (the one that carries the retrieved fact as citable context).
    synth = next(p for p in llm.stream_prompts if "--- CONTEXT ---" in p and fact in p)
    context_section = synth.split("--- CONTEXT ---", 1)[1].split("--- END CONTEXT ---", 1)[0]
    question_section = synth.split("--- CONTEXT ---", 1)[0]
    # The citable context is unpolluted by the scratchpad; the retrieved fact is present.
    assert fact in context_section
    assert forbidden not in context_section
    assert "FORBIDDEN_WC_SENTINEL" not in context_section
    # The working_context lives ONLY in the framed question portion.
    assert forbidden in question_section


def test_ask_conversation_authz_fail_closed_wrong_owner(client_db, monkeypatch):
    """Another owner's conversation → 404, even though the caller can read the brain (fail-closed,
    mirroring _brain_ids' 404)."""
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain, Conversation
    from stoa.auth.identity import Identity
    from stoa.auth.deps import current_identity
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLMBase(responses=["x"])

    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True)
    other = IdentityRow(subject="oidc|other", email="o@x.io")
    s.add_all([me, other]); s.commit()
    brain = Brain(name="mine", owner_id=me.id); s.add(brain); s.commit()
    # A conversation on MY brain but owned by SOMEONE ELSE.
    conv = Conversation(brain_id=brain.id, owner_id=other.id); s.add(conv); s.commit()
    bid, cid = str(brain.id), str(conv.id); s.close()

    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", is_owner=True, source="oidc")
    r = client_db.post(f"/brains/{bid}/ask", json={"question": "hi", "conversation_id": cid})
    assert r.status_code == 404

    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_ask_conversation_authz_fail_closed_wrong_brain_and_malformed(client_db):
    """A conversation pinned to a DIFFERENT brain → 404; a malformed conversation_id → 404 (not 500).
    Both in none-mode (owner_id None) so the failure is purely the pin/parse guard."""
    from stoa.api import deps
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLMBase(responses=["x"])

    b1 = client_db.post("/brains", json={"name": "B1"}).json()
    b2 = client_db.post("/brains", json={"name": "B2"}).json()
    cid_on_b2 = _make_conversation(client_db, b2["id"])

    # Conversation pinned to B2, but asked on B1 → 404.
    r = client_db.post(f"/brains/{b1['id']}/ask",
                       json={"question": "hi", "conversation_id": cid_on_b2})
    assert r.status_code == 404

    # Malformed conversation_id → clean 404 (mirrors _brain_ids' malformed-uuid handling), not a 500.
    r2 = client_db.post(f"/brains/{b1['id']}/ask",
                        json={"question": "hi", "conversation_id": "not-a-uuid"})
    assert r2.status_code == 404


def test_ask_stream_with_conversation_id_persists_and_regenerates_in_finally(client_db):
    """The streaming endpoint threads conversation_id + the raw question through to the generator's
    detached-session finally, where both turns persist and the working_context regenerates."""
    from stoa.api import deps
    llm = FakeLLMBase(responses=["Streamed answer.", "Current focus: X."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"])

    with client_db.stream("POST", f"/brains/{b['id']}/ask/stream",
                          json={"question": "Tell me, please.", "conversation_id": cid}) as r:
        assert r.status_code == 200
        "".join(chunk for chunk in r.iter_text())   # drain (persist runs in the finally)

    turns = _messages_for(client_db, cid)
    assert turns == [("user", "Tell me, please."), ("assistant", "Streamed answer.")]
    wc, _ = _conversation(client_db, cid)
    assert wc and wc.strip(), "streaming path must regenerate the working_context too"


def test_ask_conversation_persist_is_fail_open_on_wc_regen_error(client_db):
    """A working-context regeneration failure must NEVER break the answer: the answer still returns
    200 and BOTH turns still persist (the scratchpad simply stays at its prior state)."""
    from stoa.api import deps
    llm = _WcBoomLLM(responses=["The answer."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"], working_context="prior state")

    r = client_db.post(f"/brains/{b['id']}/ask",
                       json={"question": "still works?", "conversation_id": cid})
    assert r.status_code == 200
    assert r.json()["text"] == "The answer."
    # Turns persisted despite the regen error; working_context degraded to the prior state (fail-open).
    assert _messages_for(client_db, cid) == [("user", "still works?"), ("assistant", "The answer.")]
    wc, _ = _conversation(client_db, cid)
    assert wc == "prior state"


def test_ask_conversation_does_not_mask_record_answer_write_error(client_db, caplog):
    """A record_answer WRITE failure must surface on the answer path with correct attribution — NOT be
    swallowed + mislabeled 'conversation turn persistence failed' by the fail-open conversation handler.

    Repro: file_back=True with a title already filed (a duplicate answers/<slug>.md page) + a
    conversation_id. The 2nd ask's record_answer hits uq_pages_brain_path. Because the caller flushes
    record_answer's OWN writes BEFORE record_conversation_turn, the IntegrityError propagates out of the
    answer path (the real error) and record_conversation_turn's broad handler never sees it."""
    import logging
    import pytest
    from sqlalchemy.exc import IntegrityError
    from stoa.api import deps
    llm = FakeLLMBase(responses=["Answer one.", "wc-1", "Answer two.", "wc-2"])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"])

    # 1st ask files answers/dup-title.md AND persists the turn — succeeds.
    r1 = client_db.post(f"/brains/{b['id']}/ask",
                        json={"question": "q1?", "conversation_id": cid,
                              "file_back": True, "title": "dup title"})
    assert r1.status_code == 200

    # 2nd ask, SAME file-back title → record_answer's Page insert violates uq_pages_brain_path. The
    # write error must surface (not be caught by the conversation handler + mislabeled).
    with caplog.at_level(logging.WARNING):
        with pytest.raises(IntegrityError):
            client_db.post(f"/brains/{b['id']}/ask",
                           json={"question": "q2?", "conversation_id": cid,
                                 "file_back": True, "title": "dup title"})
    assert "conversation turn persistence failed" not in caplog.text, \
        "a record_answer write error must NOT be swallowed/mislabeled by the conversation handler"


def test_ask_conversation_updated_at_advances_even_when_scratchpad_unchanged(client_db):
    """Conversation.updated_at must advance on EVERY turn, even when build_working_context returns the
    SAME text (so working_context is not dirty and onupdate=func.now() wouldn't fire). Otherwise a
    just-active thread would sort as stale in the threads-history sidebar."""
    from stoa.api import deps
    # _WcBoomLLM.complete() raises → build_working_context fails open to the prior string, so the
    # scratchpad text is UNCHANGED across both turns — the exact case where the onupdate proxy misses.
    llm = _WcBoomLLM(responses=["Answer one.", "Answer two."])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"], working_context="prior state")

    client_db.post(f"/brains/{b['id']}/ask", json={"question": "t1?", "conversation_id": cid})
    wc1, updated1 = _conversation(client_db, cid)
    client_db.post(f"/brains/{b['id']}/ask", json={"question": "t2?", "conversation_id": cid})
    wc2, updated2 = _conversation(client_db, cid)

    # The scratchpad text never changed (fail-open) ...
    assert wc1 == "prior state" and wc2 == "prior state"
    # ... yet updated_at advanced with the 2nd turn's activity (stamped explicitly, not via the proxy).
    assert updated2 > updated1
    assert len(_messages_for(client_db, cid)) == 4  # both turns persisted


# =====================================================================================
# Chat-history piece B — one-time LLM-summarized thread titles: set on the FIRST turn,
# NEVER re-generated on later turns, fail-open to the provisional (query-derived) title.
# =====================================================================================

def test_ask_first_turn_sets_summarized_title(client_db):
    """On the FIRST turn the provisional title is upgraded to the LLM-generated topic summary."""
    from stoa.api import deps
    llm = _TitleLLM(answer="Acme is a company.", title="Pricing tiers for Acme")
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"], title="Tell me about Acme")  # provisional (query-derived)

    r = client_db.post(f"/brains/{b['id']}/ask",
                       json={"question": "Tell me about Acme.", "conversation_id": cid})
    assert r.status_code == 200
    assert _conversation_title(client_db, cid) == "Pricing tiers for Acme"
    assert llm.title_calls == 1  # generated exactly once


def test_ask_second_turn_does_not_change_title_one_time(client_db):
    """The title is generated ONCE: a second turn on the same conversation must NOT re-summarize or
    change the title (the count==2 first-turn gate never fires again)."""
    from stoa.api import deps
    llm = _TitleLLM(answer="An answer.", title="First topic summary")
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"], title="provisional")

    client_db.post(f"/brains/{b['id']}/ask", json={"question": "q1?", "conversation_id": cid})
    assert _conversation_title(client_db, cid) == "First topic summary"
    assert llm.title_calls == 1

    # Second turn: title unchanged, NO further title call (one-time).
    client_db.post(f"/brains/{b['id']}/ask", json={"question": "q2?", "conversation_id": cid})
    assert _conversation_title(client_db, cid) == "First topic summary"  # UNCHANGED
    assert llm.title_calls == 1  # not re-generated
    assert len(_messages_for(client_db, cid)) == 4  # both turns persisted


def test_ask_first_turn_title_fails_open_to_provisional(client_db):
    """A title-generation LLM error must NEVER break the answer or the turn: the answer returns 200,
    both turns persist, and the title stays the provisional (query-derived) value."""
    from stoa.api import deps
    llm = _TitleBoomLLM(answer="The answer.")
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm

    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"], title="my provisional title")

    r = client_db.post(f"/brains/{b['id']}/ask",
                       json={"question": "still works?", "conversation_id": cid})
    assert r.status_code == 200
    assert r.json()["text"] == "The answer."
    # Fail-open: title untouched, turns still persisted.
    assert _conversation_title(client_db, cid) == "my provisional title"
    assert _messages_for(client_db, cid) == [("user", "still works?"), ("assistant", "The answer.")]


# =====================================================================================
# Reopened-provenance: the ASSISTANT turn's sources[] are persisted on its
# Message (JSONB) and returned by GET /conversations/{id}/messages, so a reopened thread
# renders clickable [n] + a Sources block. User turns + legacy rows carry null (render as
# prose). Persist is fail-open + firewall-safe (deep-links to the caller's OWN retrieved
# content, never re-fed into retrieval).
# =====================================================================================

def test_ask_persists_assistant_sources_and_user_turn_is_null(client_db, monkeypatch):
    """A blocking ask that produced sources persists them on the ASSISTANT Message (n/source_id/
    stoa_url), and the USER Message's sources column is null."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    monkeypatch.setattr(deps._settings, "auth_public_origin", "https://stoa.example.com")
    llm = FakeLLM(responses=["Alice joined Acme [1].", "wc regen"])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)
    cid = _make_conversation(client_db, b["id"])

    r = client_db.post(f"/brains/{b['id']}/ask", json={"question": fact, "conversation_id": cid})
    assert r.status_code == 200
    # sanity: the LIVE response carried the source (the same grain we persist).
    assert r.json()["sources"] and r.json()["sources"][0]["source_id"] == sid

    rows = _message_rows_for(client_db, cid)
    assert [(role, text) for role, text, _ in rows] == [
        ("user", fact), ("assistant", "Alice joined Acme [1].")]
    user_sources, asst_sources = rows[0][2], rows[1][2]
    assert user_sources is None, "the user turn must carry no provenance (null)"
    assert asst_sources and isinstance(asst_sources, list), "assistant turn persists its sources"
    s0 = asst_sources[0]
    assert s0["source_id"] == sid
    assert s0["n"] == [1]
    assert s0["stoa_url"] == f"https://stoa.example.com/brains/{b['id']}/sources/{sid}#passage-0"


def test_get_conversation_messages_returns_assistant_sources(client_db, monkeypatch):
    """GET /conversations/{id}/messages returns the assistant turn's sources (SourceOutProvenance
    shape) and null on the user turn — the contract the reopened-thread renderer consumes."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    monkeypatch.setattr(deps._settings, "auth_public_origin", "https://stoa.example.com")
    llm = FakeLLM(responses=["Alice joined Acme [1].", "wc regen"])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)
    cid = _make_conversation(client_db, b["id"])
    assert client_db.post(f"/brains/{b['id']}/ask",
                          json={"question": fact, "conversation_id": cid}).status_code == 200

    body = client_db.get(f"/conversations/{cid}/messages").json()
    msgs = body["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0].get("sources") is None, "user turn returns null sources"
    asst = msgs[1]
    assert asst["sources"], "assistant turn returns its provenance"
    s0 = asst["sources"][0]
    assert s0["source_id"] == sid and s0["n"] == [1]
    assert s0["stoa_url"].endswith(f"/sources/{sid}#passage-0")
    assert s0["brain_id"] == b["id"]


def test_ask_stream_persists_assistant_sources(client_db, monkeypatch):
    """The streaming path persists the assistant turn's sources too (from retrieval.sources in the
    generator's detached-session finally), matching the `done` payload the client already got."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    monkeypatch.setattr(deps._settings, "auth_public_origin", "https://stoa.example.com")
    llm = FakeLLM(responses=["Alice joined Acme [1].", "wc regen"])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b, sid, fact = _seed_retrievable_chunk(client_db, llm)
    cid = _make_conversation(client_db, b["id"])

    with client_db.stream("POST", f"/brains/{b['id']}/ask/stream",
                          json={"question": fact, "conversation_id": cid}) as r:
        assert r.status_code == 200
        "".join(chunk for chunk in r.iter_text())   # drain (persist runs in the finally)

    rows = _message_rows_for(client_db, cid)
    assert rows[0][2] is None, "user turn: no provenance"
    asst_sources = rows[1][2]
    assert asst_sources and asst_sources[0]["source_id"] == sid
    assert asst_sources[0]["n"] == [1]


def test_ask_persists_no_sources_turn_still_persists_failopen(client_db):
    """Fail-open / no-source: an answer with NO retrievable sources (empty brain) still persists the
    turn; the assistant column carries no provenance entries (renders as prose, no crash)."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    llm = FakeLLM(responses=["No data yet.", "wc regen"])
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: llm
    b = client_db.post("/brains", json={"name": "Empty"}).json()
    cid = _make_conversation(client_db, b["id"])

    r = client_db.post(f"/brains/{b['id']}/ask",
                       json={"question": "anything?", "conversation_id": cid})
    assert r.status_code == 200
    rows = _message_rows_for(client_db, cid)
    assert [(role, text) for role, text, _ in rows] == [
        ("user", "anything?"), ("assistant", "No data yet.")]
    assert not rows[1][2], "no sources → assistant column is empty/null (renders as prose)"
    # ... and the return shape is falsy (None or []) — no empty 'Sources (0)' block.
    body = client_db.get(f"/conversations/{cid}/messages").json()
    assert not body["messages"][1].get("sources")


def test_get_conversation_messages_legacy_null_sources_renders_as_none(client_db):
    """Back-compat: a Message inserted WITHOUT sources (a pre-0029 / legacy row) → the transcript
    returns sources=None for it (renders as plain prose — today's behavior, no crash)."""
    import uuid as _uuid
    from stoa.models import Message
    b = client_db.post("/brains", json={"name": "B"}).json()
    cid = _make_conversation(client_db, b["id"])
    s = client_db._stoa_session_factory()
    s.add_all([
        Message(conversation_id=_uuid.UUID(cid), brain_id=_uuid.UUID(b["id"]),
                role="user", text="q"),
        Message(conversation_id=_uuid.UUID(cid), brain_id=_uuid.UUID(b["id"]),
                role="assistant", text="a [1] with an inert citation"),
    ])
    s.commit(); s.close()

    body = client_db.get(f"/conversations/{cid}/messages").json()
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]
    for m in body["messages"]:
        assert m.get("sources") is None, "legacy rows carry null sources"

