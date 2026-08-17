import json
import uuid

from stoa.config import Settings
from stoa.ingest.pipeline import ingest, commit_staged, _commit
from stoa.ingest.describe import DescribeResult
from stoa.ingest.reconcile import reconcile
from stoa.ingest.schemas import (
    ExtractionResult, ExtractedEntity, ReconciledNode, PlannedClaim, PlannedEdge, WritePlan)
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.providers.document import MarkItDownConverter
from stoa.repository import create_brain
from stoa.models import Node, Claim, Edge, Page, Chunk, Source, Event

EMBED_DIM = 1024


class _EmbedSpyLLM(FakeLLM):
    """FakeLLM whose embed() returns a controlled vector and records every text it was asked to
    embed — so a test can prove the commit reused a FROZEN vector instead of re-embedding."""

    def __init__(self, vec, responses=None):
        super().__init__(responses=responses or [])
        self._vec = vec
        self.embed_texts: list[str] = []

    def embed(self, text: str) -> list[float]:
        self.embed_texts.append(text)
        return self._vec


def _extraction_json():
    return json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                     {"name": "Acme", "type": "org", "summary": "Company"}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Alice joined Acme in 2020"}],
    })


def _describe_json(description: str, genre: str = "other") -> str:
    """A structured DESCRIBE response (describe_source now calls complete_structured first)."""
    return json.dumps({"description": description, "genre": genre})


def test_ingest_end_to_end_auto_commit(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    # denoise off so the single scripted response is the extraction JSON
    result = ingest(
        session=db_session, settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id, filename="notes.txt",
        raw_bytes=b"Alice joined Acme in 2020. She works at Acme.",
        context_note="company notes", denoise=False, mode="auto",
    )
    assert result.committed is True
    assert result.digest.new_entities == 2
    assert result.digest.new_claims == 1
    # graph written
    assert db_session.query(Node).filter_by(brain_id=b.id).count() == 2
    assert db_session.query(Edge).filter_by(brain_id=b.id).count() == 1
    assert db_session.query(Claim).filter_by(brain_id=b.id).count() == 1
    # pages + chunks + embeddings written, source recorded, event logged
    assert db_session.query(Page).filter_by(brain_id=b.id).count() >= 2
    chunks = db_session.query(Chunk).filter_by(brain_id=b.id).all()
    assert chunks and all(len(c.embedding) == 1024 for c in chunks)
    src = db_session.query(Source).filter_by(brain_id=b.id).one()
    assert src.status == "ingested" and src.storage_uri
    assert db_session.query(Event).filter_by(brain_id=b.id, kind="ingest").count() == 1


def test_ingest_event_summary_sanitizes_control_chars(db_session, tmp_path):
    # the sibling ingest Event summary interpolates source.title (= the
    # user/agent-supplied filename) into RAW text that renders through the same get_log →
    # LogEntryOut.summary path as the query Event. Strip control chars so a crafted title can't
    # forge extra log lines (CR/LF) or smuggle terminal-spoofing control bytes. The server-composed
    # entity/claim counts are safe and must survive. (NUL is unreachable here — the storage-key
    # guard rejects a \x00 filename before the Event write — so we exercise the reachable CR/LF/TAB/
    # control-char vector; \x00-stripping stays covered by the retrieval sanitize test.)
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    ingest(
        session=db_session, settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id, filename="my\r\nFAKE: spoofed\x07doc.md",
        raw_bytes=b"Alice joined Acme in 2020. She works at Acme.",
        context_note="company notes", denoise=False, mode="auto",
    )
    ev = db_session.query(Event).filter_by(brain_id=b.id, kind="ingest").one()
    for bad in ("\r", "\n", "\x07", "\t"):
        assert bad not in ev.summary            # control chars stripped (no forged log line)
    # the human-readable title text survives (chars merely removed, tokens concatenated) …
    assert "my" in ev.summary and "FAKE: spoofed" in ev.summary and "doc.md" in ev.summary
    # … and the server-composed counts are intact
    assert "2 entities" in ev.summary and "1 claims" in ev.summary


def test_storage_keys_are_namespaced_by_source_id(db_session, tmp_path):
    """Two uploads with the SAME filename must not collide: each source's raw + markdown
    artifacts are stored under a key containing that source's UUID."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    storage = FilesystemStorage(root=str(tmp_path))

    def run(body: bytes):
        return ingest(
            session=db_session, settings=settings, storage=storage,
            converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
            brain_id=b.id, filename="notes.txt", raw_bytes=body,
            context_note="n", denoise=False, mode="auto",
        )

    r1 = run(b"First upload about Alice.")
    r2 = run(b"Second upload, totally different bytes.")

    s1 = db_session.get(Source, r1.source_id)
    s2 = db_session.get(Source, r2.source_id)
    # distinct keys, each namespaced by its own source id, original filename retained
    assert s1.storage_uri != s2.storage_uri
    assert str(r1.source_id) in s1.storage_uri and s1.storage_uri.endswith("/notes.txt")
    assert str(r2.source_id) in s2.storage_uri and s2.storage_uri.endswith("/notes.txt")
    # both raw files actually persisted (no overwrite) — bytes round-trip independently
    assert storage.get(f"brains/{b.id}/raw/{r1.source_id}/notes.txt") == b"First upload about Alice."
    assert storage.get(f"brains/{b.id}/raw/{r2.source_id}/notes.txt") == b"Second upload, totally different bytes."


class _PromptRecordingLLM(FakeLLM):
    """FakeLLM that records every prompt passed to complete() so a test can assert
    what context reached the extraction stage."""

    def __init__(self, responses):
        super().__init__(responses=responses)
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return super().complete(prompt)


def test_ingest_threads_brain_description_into_extraction(db_session, tmp_path):
    # Brain has a description and already knows an entity; both should reach the
    # extraction prompt so the LLM can reuse canonical names.
    b = create_brain(db_session, name="B", description="canonical CRM knowledge base")
    db_session.flush()
    db_session.add(Node(brain_id=b.id, type="org", name="Globex", summary=""))
    db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    llm = _PromptRecordingLLM(responses=[_extraction_json()])
    ingest(
        session=db_session, settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(), llm=llm,
        brain_id=b.id, filename="notes.txt",
        raw_bytes=b"Some text about GBX.",
        context_note="company notes", denoise=False, mode="review",
    )
    # the extraction prompt is the one carrying the JSON instructions
    extraction_prompt = next(p for p in llm.prompts if "claims" in p and "entities" in p)
    assert "canonical CRM knowledge base" in extraction_prompt
    assert "Globex" in extraction_prompt


def test_steering_context_reaches_both_denoise_and_extract(db_session, tmp_path):
    """The load-bearing invariant (spec): the provided steering context must reach BOTH the
    denoise prompt and the extract prompt — not just be stored. A provided description keeps
    DESCRIBE off the LLM, so the only two complete() calls are denoise then extract."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    # responses[0] → denoise output, responses[1] → extraction JSON (DESCRIBE makes no LLM call
    # because a description is provided).
    llm = _PromptRecordingLLM(responses=["cleaned markdown", _extraction_json()])
    ingest(
        session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(), llm=llm,
        brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
        context_note="Q3 board minutes", description="hand-written", denoise=True, mode="review",
    )
    denoise_prompt = next(p for p in llm.prompts if "Remove boilerplate" in p)
    extraction_prompt = next(p for p in llm.prompts if "claims" in p and "entities" in p)
    assert "Q3 board minutes" in denoise_prompt
    assert "Q3 board minutes" in extraction_prompt


def test_ingest_review_mode_does_not_commit(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    result = ingest(
        session=db_session, settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id, filename="notes.txt",
        raw_bytes=b"Alice joined Acme in 2020.",
        context_note="notes", denoise=False, mode="review",
    )
    assert result.committed is False
    # raw source is still stored (immutable) but NO graph nodes yet
    assert db_session.query(Node).filter_by(brain_id=b.id).count() == 0
    assert result.write_plan is not None
    assert len(result.write_plan.nodes) == 2


def _gbx_extraction_json():
    return json.dumps({
        "entities": [{"name": "GBX", "type": "org", "summary": "ticketing"}],
        "relationships": [],
        "claims": [{"entity": "GBX", "text": "GBX had an outage in May"}],
    })


def _stage_gbx_source(db_session, tmp_path, brain_id):
    """Ingest a 'GBX' doc in review mode; return the staged source id."""
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    result = ingest(
        session=db_session, settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_gbx_extraction_json()]),
        brain_id=brain_id, filename="gbx.txt",
        raw_bytes=b"GBX had an outage in May.",
        context_note="ops notes", denoise=False, mode="review",
    )
    return result.source_id


def test_commit_merge_reuses_target_and_writes_alias(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    target = Node(brain_id=b.id, name="Globex", type="org")
    db_session.add(target); db_session.flush()
    sid = _stage_gbx_source(db_session, tmp_path, b.id)

    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                  source_id=sid, merges={"GBX": str(target.id)})

    # no new node for GBX; the claim attaches to Globex; alias learned (lowercased)
    assert db_session.query(Node).filter_by(brain_id=b.id).count() == 1
    refreshed = db_session.get(Node, target.id)
    assert "gbx" in (refreshed.aliases or [])
    assert db_session.query(Claim).filter_by(node_id=target.id).count() == 1


def test_commit_keep_separate_creates_new_node(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    target = Node(brain_id=b.id, name="Globex", type="org")
    db_session.add(target); db_session.flush()
    sid = _stage_gbx_source(db_session, tmp_path, b.id)

    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                  source_id=sid, merges={})  # no merge → keep separate

    assert db_session.query(Node).filter_by(brain_id=b.id).count() == 2
    refreshed = db_session.get(Node, target.id)
    assert "gbx" not in (refreshed.aliases or [])


def test_alias_learned_makes_next_reconcile_exact(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    target = Node(brain_id=b.id, name="Globex", type="org")
    db_session.add(target); db_session.flush()
    sid = _stage_gbx_source(db_session, tmp_path, b.id)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                  source_id=sid, merges={"GBX": str(target.id)})

    # A fresh reconcile of "GBX" now resolves to the target by alias — no candidates.
    extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
    plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]),
                     settings=settings, compute_candidates=True)
    gbx = next(n for n in plan.nodes if n.name == "GBX")
    assert gbx.existing_id == target.id
    assert gbx.candidates == []


def _new_globex_plan(vec=None):
    """A staged plan that marks 'Globex' as NEW (existing_id=None), optionally carrying a frozen
    analyze-time embedding, plus a claim + a self-referencing-free edge about it."""
    node = ReconciledNode(name="Globex", type="org", summary="ticketing", existing_id=None)
    if vec is not None:
        node.embedding = vec
    return WritePlan(
        nodes=[node],
        edges=[],
        claims=[PlannedClaim(entity_name="Globex", text="Globex had an outage in May")],
    )


def test_commit_reresolves_new_node_against_current_graph(db_session):
    # Part B — THE core bug. A staged plan marks "Globex" NEW (frozen at analyze time),
    # but a sibling file has since created a "Globex" node in the SAME brain. commit_staged used to
    # write the frozen plan verbatim → a DUPLICATE. The fix re-resolves each NEW node against the
    # LIVE graph at commit: the exact-name hit merges into the sibling instead of duplicating.
    b = create_brain(db_session, name="B"); db_session.flush()
    sibling = Node(brain_id=b.id, name="Globex", type="org", summary="")
    db_session.add(sibling); db_session.flush()
    src = Source(brain_id=b.id, title="t", storage_uri="mem://x", status="review")
    db_session.add(src); db_session.flush()

    settings = Settings(_env_file=None)
    frozen = FakeLLM(responses=[]).embed("Globex ticketing")
    plan = _new_globex_plan(vec=frozen)
    _commit(db_session, settings, FakeLLM(responses=[]), b.id, src, [], plan, page_drafts=[])

    # exactly ONE Globex node (merged into the sibling, not duplicated) …
    globex_nodes = db_session.query(Node).filter_by(brain_id=b.id, name="Globex").all()
    assert len(globex_nodes) == 1
    assert globex_nodes[0].id == sibling.id
    # … and the new claim attached to it (not to a phantom duplicate)
    assert db_session.query(Claim).filter_by(node_id=sibling.id).count() == 1
    # the sibling had no summary → the merged plan node's summary is copied in
    assert db_session.get(Node, sibling.id).summary == "ticketing"


def test_commit_reuses_frozen_embedding_without_reembedding(db_session):
    # Part B: when a NEW node carries a frozen embedding and is genuinely new (no live match),
    # commit reuses that vector and does NOT re-embed the entity text. The spy records the exact
    # texts embed() was asked for; the entity string must be absent (chunks/pages still embed).
    b = create_brain(db_session, name="B"); db_session.flush()
    src = Source(brain_id=b.id, title="t", storage_uri="mem://x", status="review")
    db_session.add(src); db_session.flush()

    settings = Settings(_env_file=None)
    frozen = [0.3] * EMBED_DIM
    spy = _EmbedSpyLLM(frozen)
    plan = _new_globex_plan(vec=frozen)
    _commit(db_session, settings, spy, b.id, src, [], plan, page_drafts=[])

    node = db_session.query(Node).filter_by(brain_id=b.id, name="Globex").one()
    assert list(node.embedding) == frozen                 # the frozen vector was stored verbatim
    assert "Globex ticketing" not in spy.embed_texts      # the entity text was NOT re-embedded


def test_commit_new_node_without_frozen_embedding_falls_back_to_embed(db_session):
    # Auto-mode has no frozen embedding → commit embeds the entity text at write time (the
    # byte-identical fallback). The spy proves the entity string WAS embedded here.
    b = create_brain(db_session, name="B"); db_session.flush()
    src = Source(brain_id=b.id, title="t", storage_uri="mem://x", status="review")
    db_session.add(src); db_session.flush()

    spy = _EmbedSpyLLM([0.5] * EMBED_DIM)
    plan = _new_globex_plan(vec=None)  # no frozen embedding (auto path)
    _commit(db_session, Settings(_env_file=None), spy, b.id, src, [], plan, page_drafts=[])
    assert "Globex ticketing" in spy.embed_texts


def _acme_plan():
    """A plan marking 'Acme' NEW (auto path — no frozen embedding), with one claim about it."""
    return WritePlan(
        nodes=[ReconciledNode(name="Acme", type="org", summary="", existing_id=None)],
        edges=[],
        claims=[PlannedClaim(entity_name="Acme", text="Acme shipped in Q1")],
    )


def test_concurrent_commits_into_one_brain_do_not_duplicate(pg_url):
    # Part D — the concurrency teeth. Two independent sessions (two engines on the same
    # pg17) both commit a plan marking "Acme" NEW into the SAME brain. brain_commit_lock at the top
    # of _commit serializes them: session B blocks until A commits, then B's Part-B re-resolve sees
    # A's committed Acme and merges → exactly ONE Acme (not a duplicate).
    #
    # TEETH: removing `brain_commit_lock(session, brain_id)` from _commit makes this test RED — B
    # would run concurrently, read the graph before A's (uncommitted, hence invisible under READ
    # COMMITTED) write, find no Acme, and create a duplicate. Verified manually once in the dev loop.
    import threading
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from stoa.models import Base

    engine_a = create_engine(pg_url, future=True)
    engine_b = create_engine(pg_url, future=True)
    with engine_a.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine_a)
    Base.metadata.create_all(engine_a)

    settings = Settings(_env_file=None)
    # Brain committed up front so both sessions see it.
    with Session(engine_a) as s:
        s.begin()
        b = create_brain(s, name="B")
        s.commit()
        bid = b.id

    a_in_critical = threading.Event()   # A holds the lock + wrote Acme (uncommitted)
    a_may_commit = threading.Event()    # test lets A commit + release the lock
    b_done = threading.Event()          # B finished its whole commit
    errors: dict[str, BaseException] = {}

    def worker_a():
        try:
            with Session(engine_a) as sa:
                sa.begin()
                src = Source(brain_id=bid, title="a", storage_uri="mem://a", status="review")
                sa.add(src); sa.flush()
                _commit(sa, settings, FakeLLM(responses=[]), bid, src, [], _acme_plan(),
                        page_drafts=[])
                a_in_critical.set()
                a_may_commit.wait(timeout=10)
                sa.commit()
        except BaseException as exc:    # noqa: BLE001 — surface any worker failure to the test
            errors["a"] = exc
            a_in_critical.set()

    def worker_b():
        try:
            with Session(engine_b) as sb:
                sb.begin()
                src = Source(brain_id=bid, title="b", storage_uri="mem://b", status="review")
                sb.add(src); sb.flush()
                _commit(sb, settings, FakeLLM(responses=[]), bid, src, [], _acme_plan(),
                        page_drafts=[])   # BLOCKS here on brain_commit_lock until A commits
                sb.commit()
        except BaseException as exc:    # noqa: BLE001
            errors["b"] = exc
        finally:
            b_done.set()

    ta = threading.Thread(target=worker_a); ta.start()
    assert a_in_critical.wait(timeout=8), "worker A never entered the critical section"
    assert "a" not in errors, f"worker A failed: {errors.get('a')!r}"

    tb = threading.Thread(target=worker_b); tb.start()
    # While A holds the lock, B must stay blocked inside _commit — it must NOT finish yet.
    assert not b_done.wait(timeout=1.5), "B committed while A held the lock — lock not serializing"
    a_may_commit.set()                                  # release A → B unblocks + re-resolves
    assert b_done.wait(timeout=10), "B never finished after A released the lock"
    ta.join(timeout=10); tb.join(timeout=10)
    assert not errors, f"worker(s) failed: {errors}"

    with Session(engine_a) as s:
        acme = s.query(Node).filter_by(brain_id=bid, name="Acme").all()
        assert len(acme) == 1, f"expected exactly one Acme node, got {len(acme)}"
    engine_a.dispose(); engine_b.dispose()


def test_review_preview_reflects_current_graph(db_session, tmp_path):
    # Part C — the honest, NON-MUTATING live preview. A plan staged "GBX" as NEW (frozen
    # at analyze time). A sibling file then created a "GBX" node in the graph. Opening the review
    # (get_staged_plan → refresh_preview) must now show GBX as an UPDATE (existing_id set), so the
    # "N new entities" badge stops lying — WITHOUT mutating the frozen staged_plan.
    from stoa.ingest.pipeline import get_staged_plan
    b = create_brain(db_session, name="B"); db_session.flush()
    sid = _stage_gbx_source(db_session, tmp_path, b.id)

    # Frozen plan says GBX is new (existing_id is None) …
    raw_before = db_session.get(Source, sid).staged_plan["plan"]
    gbx_before = next(n for n in raw_before["nodes"] if n["name"] == "GBX")
    assert gbx_before["existing_id"] is None

    # … then a sibling creates the GBX node.
    sibling = Node(brain_id=b.id, name="GBX", type="org")
    db_session.add(sibling); db_session.flush()

    settings = Settings(_env_file=None)
    preview = get_staged_plan(session=db_session, source_id=sid, settings=settings)
    gbx = next(n for n in preview.nodes if n.name == "GBX")
    assert gbx.existing_id == sibling.id           # now shown as an update (is_new == False)
    assert gbx.candidates == []                    # exact hit clears fuzzy candidates

    # The frozen extraction is UNCHANGED — the preview is display-only, commit stays authoritative.
    raw_after = db_session.get(Source, sid).staged_plan["plan"]
    gbx_after = next(n for n in raw_after["nodes"] if n["name"] == "GBX")
    assert gbx_after["existing_id"] is None, "refresh_preview must NOT mutate source.staged_plan"


def test_digest_reports_silent_sibling_merges(db_session, tmp_path):
    # Part E — surface the silent merges. A plan is staged calling "GBX" NEW (empty brain
    # at analyze time); a SIBLING file then creates "GBX" before this one commits; the commit
    # re-resolve (Part B) silently merges into the sibling instead of duplicating. The digest must
    # REPORT that (merged_from_siblings == 1) so the success view can be honest. Order matters: the
    # entity must be new at ANALYZE time and only appear in the graph before COMMIT.
    b = create_brain(db_session, name="B"); db_session.flush()
    sid = _stage_gbx_source(db_session, tmp_path, b.id)   # staged NEW (brain empty)
    sibling = Node(brain_id=b.id, name="GBX", type="org")  # sibling appears AFTER staging
    db_session.add(sibling); db_session.flush()

    settings = Settings(_env_file=None)
    result = commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                           source_id=sid, merges={})   # no explicit merge → Part B silently merges
    assert db_session.query(Node).filter_by(brain_id=b.id, name="GBX").count() == 1
    assert result.digest.merged_from_siblings == 1


def test_digest_no_silent_merge_when_none(db_session, tmp_path):
    # A clean commit into an empty brain silently merges nothing → merged_from_siblings == 0.
    b = create_brain(db_session, name="B"); db_session.flush()
    sid = _stage_gbx_source(db_session, tmp_path, b.id)
    result = commit_staged(session=db_session, settings=Settings(_env_file=None),
                           llm=FakeLLM(responses=[]), source_id=sid, merges={})
    assert result.digest.merged_from_siblings == 0


def test_ingest_resume_skips_extract_when_checkpointed(db_session, tmp_path, monkeypatch):
    """When EXTRACT is checkpointed, resume loads its stored output from storage and does NOT
    call the LLM extractor again."""
    import uuid, json
    from stoa.ingest import pipeline as P
    from stoa.ingest.stages import Stage
    from stoa.ingest.schemas import ExtractionResult

    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    storage = FilesystemStorage(root=str(tmp_path))
    source_id = uuid.uuid4()
    raw = b"Alice joined Acme in 2020."

    # Pre-seed storage with the converted markdown + an extraction JSON, and hand ingest a
    # ResumeState marking store_raw/convert/extract complete so it jumps past extract.
    conv_key = P._md_key(b.id, source_id, "notes.txt", "converted")
    storage.put(conv_key, raw)
    extraction = ExtractionResult.model_validate(json.loads(_extraction_json()))
    extr_key = P._extraction_key(b.id, source_id)
    storage.put(extr_key, extraction.model_dump_json().encode())

    resume = P.ResumeState(
        completed={Stage.STORE_RAW, Stage.CONVERT, Stage.EXTRACT},
        outputs={Stage.CONVERT: conv_key, Stage.EXTRACT: extr_key},
    )

    # Spy: extract() must NOT be called.
    calls = {"extract": 0}
    orig = P.extract
    def spy(*a, **k):
        calls["extract"] += 1
        return orig(*a, **k)
    monkeypatch.setattr(P, "extract", spy)

    result = ingest(
        session=db_session, settings=settings, storage=storage,
        converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id, filename="notes.txt", raw_bytes=raw, context_note="",
        denoise=False, mode="review", source_id=source_id, resume=resume,
    )
    assert calls["extract"] == 0
    assert result.source_id == source_id   # stable id reused, not regenerated


def test_checkpointed_keys_are_retrievable_from_storage(db_session, tmp_path):
    """Every value ingest() checkpoints must be a key storage.get() accepts — NOT a put() URI.
    Guards the CONVERT/DENOISE key-vs-URI regression: a real resume reads these back."""
    import uuid
    from stoa.ingest import pipeline as P
    from stoa.ingest.progress import ProgressReporter

    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    storage = FilesystemStorage(root=str(tmp_path))

    captured = {}   # stage -> output_key passed to checkpoint
    class Capturing(ProgressReporter):
        def checkpoint(self, stage, output_key=None):
            if output_key is not None:
                captured[stage] = output_key

    # FakeLLM replays by index: with denoise=True the pipeline calls the LLM twice in order
    # (1st = denoise_markdown output, 2nd = extraction JSON).
    llm = FakeLLM(responses=["Alice joined Acme in 2020.", _extraction_json()])

    P.ingest(session=db_session, settings=settings, storage=storage,
             converter=MarkItDownConverter(), llm=llm,
             brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
             context_note="", description="seed desc", denoise=True, mode="review",
             reporter=Capturing())

    assert captured, "expected checkpoints to be captured"
    # Every checkpointed key (convert, denoise, extract, reconcile) must be retrievable.
    for stage, key in captured.items():
        assert not key.startswith("file://"), f"{stage} checkpointed a URI, not a key: {key}"
        storage.get(key)   # must NOT raise KeyError


def test_ingest_resume_denoise_loads_checkpointed_keys(db_session, tmp_path, monkeypatch):
    """A denoise-enabled resume must load DENOISE/EXTRACT from storage (not recompute) using
    the EXACT keys the real reporter persisted — guarding against the key-vs-URI regression."""
    import uuid
    from stoa.ingest import pipeline as P
    from stoa.ingest.progress import ProgressReporter

    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    storage = FilesystemStorage(root=str(tmp_path))
    sid = uuid.uuid4()

    # First run: capture exactly what the pipeline checkpoints (plain keys, per the fix).
    captured = {}
    class Capturing(ProgressReporter):
        def checkpoint(self, stage, output_key=None):
            if output_key is not None:
                captured[stage] = output_key

    llm1 = FakeLLM(responses=["Alice joined Acme in 2020.", _extraction_json()])
    P.ingest(session=db_session, settings=settings, storage=storage,
             converter=MarkItDownConverter(), llm=llm1,
             brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
             context_note="", description="seed desc", denoise=True, mode="review",
             source_id=sid, reporter=Capturing())
    # The first run persisted the storage artifacts (on disk) and a Source row reusing `sid`.
    # A real resume runs against a fresh DB transaction where that row doesn't yet exist, so
    # drop it here; the storage files (what resume reads back) remain on the filesystem.
    db_session.delete(db_session.get(Source, sid)); db_session.flush()

    # Build a ResumeState from the REAL captured keys, marking denoise+extract done.
    resume = P.ResumeState(
        completed={P.Stage.STORE_RAW, P.Stage.CONVERT, P.Stage.DESCRIBE,
                   P.Stage.DENOISE, P.Stage.EXTRACT},
        outputs={k: captured[k] for k in
                 (P.Stage.CONVERT, P.Stage.DESCRIBE, P.Stage.DENOISE, P.Stage.EXTRACT)},
    )

    # Spies: neither denoise nor extract should run on resume.
    calls = {"denoise": 0, "extract": 0}
    orig_denoise, orig_extract = P.denoise_markdown, P.extract
    monkeypatch.setattr(P, "denoise_markdown",
                        lambda *a, **k: (calls.__setitem__("denoise", calls["denoise"] + 1)
                                         or orig_denoise(*a, **k)))
    monkeypatch.setattr(P, "extract",
                        lambda *a, **k: (calls.__setitem__("extract", calls["extract"] + 1)
                                         or orig_extract(*a, **k)))

    # Second run resumes; an empty FakeLLM would raise if denoise/extract actually fired.
    result = P.ingest(session=db_session, settings=settings, storage=storage,
                      converter=MarkItDownConverter(), llm=FakeLLM(responses=[]),
                      brain_id=b.id, filename="notes.txt",
                      raw_bytes=b"Alice joined Acme in 2020.", context_note="",
                      description="seed desc", denoise=True, mode="review",
                      source_id=sid, resume=resume)

    assert calls["denoise"] == 0 and calls["extract"] == 0
    assert result.source_id == sid


def test_ingest_fresh_run_uses_supplied_source_id(db_session, tmp_path):
    """source_id passed but no resume → normal full run, but the Source uses the supplied id."""
    import uuid
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    sid = uuid.uuid4()
    result = ingest(
        session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
        context_note="", denoise=False, mode="auto", source_id=sid,
    )
    assert result.source_id == sid
    assert result.committed is True


def test_provided_description_is_stored_without_calling_the_llm(db_session, tmp_path, monkeypatch):
    """When a per-file description is supplied, DESCRIBE stores it verbatim and does NOT call
    describe_source (no LLM cost for user-provided text)."""
    from stoa.ingest import pipeline as P
    calls = {"describe": 0}
    monkeypatch.setattr(P, "describe_source",
                        lambda *a, **k: (calls.__setitem__("describe", calls["describe"] + 1)
                                         or DescribeResult(description="x", genre="other")))
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    result = ingest(
        session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
        context_note="company notes", description="My hand-written summary",
        denoise=False, mode="auto",
    )
    src = db_session.get(Source, result.source_id)
    assert src.description == "My hand-written summary"
    assert calls["describe"] == 0


def test_blank_description_is_auto_generated(db_session, tmp_path):
    """With no description, DESCRIBE calls the summarizer and stores its output."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    # denoise off → with auto-describe the LLM is called twice in order: describe, then extract.
    llm = FakeLLM(responses=[_describe_json("A note about Alice joining Acme."), _extraction_json()])
    result = ingest(
        session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(), llm=llm,
        brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
        context_note="", description="", denoise=False, mode="auto",
    )
    src = db_session.get(Source, result.source_id)
    assert src.description == "A note about Alice joining Acme."


def test_ingest_persists_genre_and_feeds_extraction(db_session, tmp_path):
    """DESCRIBE infers a genre → persisted on Source.content_type → fed to extraction."""
    import json
    from stoa.ingest import pipeline as P
    from stoa.providers.llm import FakeLLM
    from stoa.models import Source
    from stoa.config import Settings
    from stoa.repository import create_brain

    # Spy on extract() to capture the source_description + genre it's handed.
    seen = {}
    real_extract = P.extract
    def _spy(llm, chunks, context_note, **kw):
        seen.update(kw)
        return real_extract(llm, chunks, context_note, **kw)

    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(P, "extract", _spy)
    try:
        # Scripted FakeLLM responses in pipeline call order: DESCRIBE (structured JSON) → EXTRACT.
        describe = json.dumps({"description": "Standup recording", "genre": "transcript"})
        extract_json = json.dumps({"entities": [], "relationships": [], "claims": []})
        llm = FakeLLM(responses=[describe, extract_json, extract_json, extract_json])
        b = create_brain(db_session, name="B"); db_session.flush()
        # content_aware_extraction defaults OFF (the eval was a null on the realistic corpus); enable it explicitly
        # here so we exercise the genre/description-into-extract THREADING path. Genre is persisted
        # on the source regardless of the flag (asserted below); the flag only gates what reaches extract().
        settings = Settings(_env_file=None, storage_fs_root=str(tmp_path), content_aware_extraction=True)
        from stoa.providers.storage import get_storage
        from stoa.providers.document import get_converter
        P.ingest(session=db_session, settings=settings, storage=get_storage(settings),
                 converter=get_converter(settings), llm=llm, brain_id=b.id,
                 filename="standup.txt",
                 raw_bytes=b"Alice: hi\nBob: hello\nAlice: ready?\nBob: yes\n",
                 context_note="", denoise=False, mode="auto")
        src = db_session.query(Source).filter_by(brain_id=b.id).one()
        assert src.content_type == "transcript"          # genre persisted regardless of the flag
        assert seen.get("genre") == "transcript"          # flag ON → genre threaded into extract()
        assert seen.get("source_description") == "Standup recording"
    finally:
        mp.undo()


def test_genre_survives_resume(db_session, tmp_path):
    """Resilience: a resumed ingest restores the LLM-inferred genre from its checkpoint,
    not just the description. Uses 'spec' (which sniff_genre cannot detect) to prove the value
    came from storage, not a re-sniff."""
    import json, uuid
    from stoa.ingest import pipeline as P
    from stoa.ingest.progress import ProgressReporter
    from stoa.providers.llm import FakeLLM
    from stoa.models import Source
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    storage = FilesystemStorage(root=str(tmp_path))
    sid = uuid.uuid4()

    captured = {}
    class Capturing(ProgressReporter):
        def checkpoint(self, stage, output_key=None):
            if output_key is not None:
                captured[stage] = output_key

    describe = json.dumps({"description": "The widget service API spec.", "genre": "spec"})
    # First run (review mode, denoise off): DESCRIBE structured JSON, then EXTRACT.
    P.ingest(session=db_session, settings=settings, storage=storage,
             converter=MarkItDownConverter(),
             llm=FakeLLM(responses=[describe, _extraction_json()]),
             brain_id=b.id, filename="spec.txt",
             raw_bytes=b"The widget service exposes a REST endpoint. It requires an API key.",
             context_note="", description="", denoise=False, mode="review", source_id=sid,
             reporter=Capturing())
    src = db_session.query(Source).filter_by(id=sid).one()
    assert src.content_type == "spec"      # genre inferred + persisted on first run

    # Simulate the rollback: drop the Source row; storage checkpoints remain.
    db_session.delete(db_session.get(Source, sid)); db_session.flush()

    # Resume with DESCRIBE complete. The genre must be restored from storage (sniff would give "").
    resume = P.ResumeState(
        completed={P.Stage.STORE_RAW, P.Stage.CONVERT, P.Stage.DESCRIBE},
        outputs={k: captured[k] for k in (P.Stage.CONVERT, P.Stage.DESCRIBE)})
    P.ingest(session=db_session, settings=settings, storage=storage,
             converter=MarkItDownConverter(),
             llm=FakeLLM(responses=[_extraction_json()]),  # no DESCRIBE call on resume
             brain_id=b.id, filename="spec.txt",
             raw_bytes=b"The widget service exposes a REST endpoint. It requires an API key.",
             context_note="", description="", denoise=False, mode="review", source_id=sid,
             resume=resume, reporter=Capturing())
    src2 = db_session.query(Source).filter_by(id=sid).one()
    assert src2.content_type == "spec"     # FAILS before the fix (would be "" → genre lost on resume)


def test_describe_is_checkpointed_and_resume_does_not_resummarize(db_session, tmp_path, monkeypatch):
    """A resume with DESCRIBE complete loads the stored description and never calls the summarizer."""
    import uuid
    from stoa.ingest import pipeline as P
    from stoa.ingest.progress import ProgressReporter
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    storage = FilesystemStorage(root=str(tmp_path))
    sid = uuid.uuid4()

    captured = {}
    class Capturing(ProgressReporter):
        def checkpoint(self, stage, output_key=None):
            if output_key is not None:
                captured[stage] = output_key

    # First run (auto-describe). denoise off → responses: describe, extract.
    P.ingest(session=db_session, settings=settings, storage=storage,
             converter=MarkItDownConverter(), llm=FakeLLM(responses=[_describe_json("Auto desc."), _extraction_json()]),
             brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
             context_note="", description="", denoise=False, mode="review", source_id=sid,
             reporter=Capturing())
    assert P.Stage.DESCRIBE in captured
    # storage round-trips the checkpointed description
    assert storage.get(captured[P.Stage.DESCRIBE]).decode() == "Auto desc."

    # Drop the staged Source row; storage files remain (what resume reads back).
    db_session.delete(db_session.get(Source, sid)); db_session.flush()

    calls = {"describe": 0}
    monkeypatch.setattr(P, "describe_source",
                        lambda *a, **k: (calls.__setitem__("describe", calls["describe"] + 1)
                                         or DescribeResult(description="NO", genre="other")))
    resume = P.ResumeState(
        completed={P.Stage.STORE_RAW, P.Stage.CONVERT, P.Stage.DESCRIBE},
        outputs={k: captured[k] for k in (P.Stage.CONVERT, P.Stage.DESCRIBE)},
    )
    result = P.ingest(session=db_session, settings=settings, storage=storage,
                      converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
                      brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
                      context_note="", description="", denoise=False, mode="review",
                      source_id=sid, resume=resume)
    assert calls["describe"] == 0
    src = db_session.get(Source, result.source_id)
    assert src.description == "Auto desc."


def test_commit_staged_applies_description_override(db_session, tmp_path):
    """Editing the description at review time overrides the staged value on commit."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    staged = ingest(
        session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_describe_json("auto"), _extraction_json()]),
        brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
        context_note="", description="", denoise=False, mode="review",
    )
    sid = staged.source_id
    assert db_session.get(Source, sid).description == "auto"

    commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                  source_id=sid, description="Edited at review time")
    assert db_session.get(Source, sid).description == "Edited at review time"


def test_commit_staged_keeps_description_when_override_is_none(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    staged = ingest(
        session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_describe_json("auto"), _extraction_json()]),
        brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice joined Acme in 2020.",
        context_note="", description="", denoise=False, mode="review",
    )
    commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                  source_id=staged.source_id, description=None)


def test_ingest_result_reports_touched_node_ids(db_session, tmp_path):
    import json
    from stoa.config import Settings
    from stoa.ingest.pipeline import ingest
    from stoa.providers.document import MarkItDownConverter
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage
    from stoa.repository import create_brain

    b = create_brain(db_session, name="B"); db_session.flush()
    payload = json.dumps({"entities": [{"name": "Alice", "type": "person", "summary": ""},
                                       {"name": "Acme", "type": "org", "summary": ""}],
                          "relationships": [], "claims": []})
    res = ingest(session=db_session, settings=Settings(_env_file=None, storage_fs_root=str(tmp_path)),
                 storage=FilesystemStorage(root=str(tmp_path)), converter=MarkItDownConverter(),
                 llm=FakeLLM(responses=[payload]), brain_id=b.id, filename="s.txt",
                 raw_bytes=b"Alice at Acme.", context_note="n", description="d",
                 denoise=False, mode="auto")
    assert len(res.touched_node_ids) == 2          # both entities touched
    from stoa.models import Node
    ids = {str(n.id) for n in db_session.query(Node).filter_by(brain_id=b.id)}
    assert set(res.touched_node_ids) == ids
