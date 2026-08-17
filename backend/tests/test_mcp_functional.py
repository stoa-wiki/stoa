"""Functional tests for the MCP tools: real DB, real seeded data, fake LLM. Proves real use cases
are solved by one tool or a COMBINATION — not just that each tool is wired.

Two layers here:

1. Per-tool functional tests — a single tool against real seeded graph rows (concise/full detail,
   superseded-claim visibility, alias resolution, visible-set scoping).

2. Real-use-case COMBINATION flows — the heart of this file. An agent accomplishing a knowledge-
   work task by chaining the tools:
     * Flow 1 (contribute → consult): auto_write ON — ingest a doc, then ask/lookup the entity it
       introduced. The full write→read loop across the tools.
     * Flow 2 (the review gate blocks retrieval): auto_write OFF — an agent-ingested doc is STAGED
       (awaiting_review, NOT retrievable) until a human commits it, then it becomes retrievable.
       This is the write-safety guarantee.
     * Flow 3 (can't consult a brain you can't see): cross-tenant read isolation end-to-end.

Making ingest deterministic (KEY): the write tool's real `_dispatch_ingest` spawns a background
THREAD (non-deterministic). These functional tests monkeypatch it with a SYNCHRONOUS dispatch that
calls the real `ingest(...)` pipeline inline (the same synchronous path the eval harness uses in
stoa/eval/corpus.py) and commits — so `ingest_document_tool`'s REAL logic (authorize + the
auto_write→mode decision) stays in the loop; only the dispatch mechanism becomes synchronous. The
FakeLLM replays a scripted extraction JSON, so a KNOWN entity ("Zephyr") and a KNOWN fact enter the
graph deterministically (mirrors tests/test_ingest_pipeline.py's FakeLLM setup).
"""
import json
import tempfile
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.auth.identity import resolve_none
from stoa.config import Settings
from stoa.models import Base
from stoa.providers.llm import FakeLLM


def _brain(db_session, name, owner_id=None, auto_write=False):
    from stoa.models import Brain
    b = Brain(name=name, owner_id=owner_id, auto_write=auto_write)
    db_session.add(b); db_session.flush(); return b


def _tmp() -> str:
    """A fresh filesystem storage root for a flow (the FakeLLM ingest writes raw + markdown here).
    tmp_path isn't used because the synchronous dispatch closure captures one storage root shared
    across the flow's several sessions."""
    return tempfile.mkdtemp(prefix="stoa-mcp-func-")


# --------------------------------------------------------------------------------------------------
# Per-tool functional tests (real DB, real seeded rows, fake LLM)
# --------------------------------------------------------------------------------------------------


def test_lookup_entity_full_returns_claims_and_relationships(db_session):
    from stoa.mcp import tools
    from stoa.models import Node, Claim, Edge
    b = _brain(db_session, "research")
    acme = Node(brain_id=b.id, name="Acme", aliases=["acme corp"], summary="A company.")
    beta = Node(brain_id=b.id, name="Beta"); db_session.add_all([acme, beta]); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=acme.id, text="Acme acquired Beta.", status="active"))
    db_session.add(Claim(brain_id=b.id, node_id=acme.id, text="Acme was founded in 1999.",
                         status="superseded"))
    db_session.add(Edge(brain_id=b.id, src_node_id=acme.id, dst_node_id=beta.id, relation="acquired"))
    db_session.flush()
    concise = tools.lookup_entity_tool(session=db_session, ident=resolve_none(), name="Acme",
                                       brain="research", request=None, detail="concise")
    assert concise.entity.name == "Acme" and "acme corp" in concise.entity.aliases
    assert any("acquired Beta" in c.text for c in concise.claims)
    assert not any("founded in 1999" in c.text for c in concise.claims)  # superseded hidden
    assert any(r.relation == "acquired" and r.other_entity == "Beta" for r in concise.relationships)
    full = tools.lookup_entity_tool(session=db_session, ident=resolve_none(), name="Acme",
                                    brain="research", request=None, detail="full")
    assert any("founded in 1999" in c.text for c in full.claims)  # superseded shown
    # alias resolves case-insensitively (aliases stored lowercased by the pipeline)
    via_alias = tools.lookup_entity_tool(session=db_session, ident=resolve_none(), name="Acme Corp",
                                         brain="research", request=None, detail="concise")
    assert via_alias.entity.name == "Acme"


def test_lookup_entity_not_found_is_actionable_error(db_session):
    """A miss is a loud, actionable MCPToolError (not a None/empty result) — no silent failure."""
    from stoa.mcp import tools
    from stoa.mcp.errors import MCPToolError
    _brain(db_session, "research")
    with pytest.raises(MCPToolError, match="No entity"):
        tools.lookup_entity_tool(session=db_session, ident=resolve_none(), name="Ghost",
                                 brain="research", request=None, detail="concise")


def test_list_brains_scopes_to_visible_set(db_session):
    from stoa.mcp import tools
    from stoa.models import Identity as IdentityRow, BrainGrant
    from stoa.auth.identity import Identity
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True)
    other = IdentityRow(subject="oidc|other", email="o@x.io", is_owner=False)
    db_session.add_all([me, other]); db_session.flush()
    _brain(db_session, "mine", owner_id=me.id)
    theirs = _brain(db_session, "theirs", owner_id=other.id)
    shared = _brain(db_session, "shared", owner_id=other.id)
    db_session.add(BrainGrant(brain_id=shared.id, identity_id=me.id, role="read")); db_session.flush()
    ident = Identity(subject="oidc|me", email="me@x.io", is_owner=True, source="oidc")
    from stoa.mcp.auth import _RequestShim
    # Empty-header shim = no bearer → brain_scope None → unconfined (visible-set scoping only).
    out = tools.list_brains_tool(session=db_session, ident=ident, request=_RequestShim())
    names = {b.name for b in out.brains}
    assert names == {"mine", "shared"}  # NOT "theirs"


def test_list_brains_reports_auto_write_posture(db_session):
    """The write posture is server-side truth the agent can read but never set — surfaced honestly
    on the brain summary so the agent knows whether its writes stage for review or auto-commit."""
    from stoa.mcp import tools
    from stoa.mcp.auth import _RequestShim
    _brain(db_session, "curated", auto_write=False)
    _brain(db_session, "trusted", auto_write=True)
    out = tools.list_brains_tool(session=db_session, ident=resolve_none(), request=_RequestShim())
    posture = {b.name: b.auto_write for b in out.brains}
    assert posture == {"curated": False, "trusted": True}


# --------------------------------------------------------------------------------------------------
# Shared machinery for the combination flows
# --------------------------------------------------------------------------------------------------


# A scripted extraction that introduces a KNOWN entity ("Zephyr") + a KNOWN fact, so the graph
# lands deterministically under the FakeLLM (mirrors _extraction_json() in test_ingest_pipeline.py).
def _zephyr_extraction_json() -> str:
    return json.dumps({
        "entities": [{"name": "Zephyr", "type": "product",
                      "summary": "A lightweight in-memory cache engine."},
                     {"name": "Acme", "type": "org", "summary": "The company that ships Zephyr."}],
        "relationships": [{"source": "Acme", "target": "Zephyr", "relation": "ships"}],
        "claims": [{"entity": "Zephyr", "text": "Zephyr sustains 2 million reads per second."}],
    })


_ZEPHYR_DOC = (b"Zephyr is a lightweight in-memory cache engine shipped by Acme. "
               b"In production Zephyr sustains 2 million reads per second.")


@pytest.fixture()
def factory(pg_url):
    """A real COMMITTING session factory against the throwaway Postgres — the same shape the
    runner/eval tests use. The combination flows need durable commits across transactions (the
    synchronous ingest commits, then a separate `run_commit_job` transaction reads the staged
    source), which a single uncommitted `db_session` can't provide."""
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    engine.dispose()


def _sync_dispatch_factory(session_factory, settings, llm):
    """Build a SYNCHRONOUS replacement for tools._dispatch_ingest that runs the REAL ingest
    pipeline inline (no thread) on a committed transaction, using the SAME args the real dispatch
    builds (a source_id, raw stored under the namespaced key, and the mode the tool decided).

    This keeps ingest_document_tool's real logic in the loop — it still authorizes and derives
    mode from brain.auto_write; only the off-thread dispatch becomes an inline synchronous call
    that the test can deterministically await. Returns (dispatch_fn, captured) where captured
    records the source_id/job_id/mode for the flow to assert on and drive the commit gate."""
    from stoa.ingest.pipeline import ingest, _raw_key
    from stoa.providers.storage import get_storage
    from stoa.providers.document import get_converter
    from stoa.api.routes.ingest import _create_job

    storage = get_storage(settings)
    converter = get_converter(settings)
    captured: dict = {}

    def _dispatch(*, session_factory, settings, providers, brain_id, content, file_uri,
                  title, source_note, mode, raw_bytes=None, filename=None) -> uuid.UUID:
        source_id = uuid.uuid4()
        # Mirror the real _dispatch_ingest byte-source priority: pre-resolved raw_bytes+filename
        # (the local-path branch) first, else content (text), else file_uri (storage key).
        if raw_bytes is not None:
            fname = filename or ((title or "mcp-document") + ".bin")
            raw = raw_bytes
        else:
            fname = (title or "mcp-document") + ".md"
            raw = content.encode() if content is not None else storage.get(file_uri)
        # Persist the immutable raw exactly as the real dispatch does (namespaced by source_id).
        storage.put(_raw_key(brain_id, source_id, fname), raw)
        # Run the REAL pipeline synchronously, committed, on its own transaction (the same path
        # stoa/eval/corpus.py drives). denoise=False so the single scripted FakeLLM response is
        # the extraction JSON (no extra denoise/describe call to script). A user-provided
        # description keeps DESCRIBE off the LLM too, so exactly one complete() call happens.
        with session_factory() as s:
            ingest(session=s, settings=settings, storage=storage, converter=converter, llm=llm,
                   brain_id=brain_id, filename=fname, raw_bytes=raw,
                   context_note=source_note or "", description=(source_note or "an agent-ingested note"),
                   denoise=False, mode=mode, source_id=source_id)
            s.commit()
        # Create the real analyze job row AFTER the source exists (the FK ingest_jobs.source_id →
        # sources.id requires the row) so ingest_status_tool has a job to poll. On the auto path the
        # pipeline already committed, so the job represents completed work → mark it done; on review
        # it stays 'pending' and awaiting_review is derived from the staged source, not the job.
        job_id = _create_job(session_factory, brain_id=brain_id, kind="analyze",
                             source_id=source_id,
                             job_input={"source_id": str(source_id), "mode": mode},
                             max_attempts=settings.ingest_max_attempts)
        if mode == "auto":
            from stoa.models import IngestJob
            with session_factory() as s:
                s.get(IngestJob, job_id).status = "done"
                s.commit()
        captured.update(source_id=source_id, job_id=job_id, mode=mode)
        return job_id

    return _dispatch, captured


# --------------------------------------------------------------------------------------------------
# Flow 1 — contribute → consult (UC4 → UC5 → UC1 → UC3): the full write → read loop.
# --------------------------------------------------------------------------------------------------


def test_flow_contribute_then_consult(factory, monkeypatch):
    """auto_write ON: an agent ingests a doc, the job completes (NOT awaiting review), and the
    entity the doc introduced is immediately retrievable — proving the write→read loop end-to-end.

    FakeLLM's synthesis is canned, so we assert on RETRIEVAL, not the answer text: (a) lookup_entity
    finds the new "Zephyr" entity with its claim, and (b) stoa_ask's citations reference the
    ingested source. Together these prove the graph + chunks/embeddings genuinely landed and are
    reachable by the read tools."""
    from stoa.mcp import tools
    from stoa.repository import create_brain

    settings = Settings(_env_file=None, storage_fs_root=_tmp())
    # Seed a brain with auto_write ON (owner opt-in) in a committed txn.
    with factory() as s:
        b = create_brain(s, name="research")
        b.auto_write = True
        s.commit()
        bname = b.name
        bid = b.id

    llm = FakeLLM(responses=[_zephyr_extraction_json()])
    dispatch, captured = _sync_dispatch_factory(factory, settings, llm)
    monkeypatch.setattr(tools, "_dispatch_ingest", dispatch)

    # UC4/UC5 — the agent contributes a document. ingest_document_tool's REAL logic runs: it
    # authorizes write, reads auto_write=True off the brain → mode="auto", then dispatches.
    with factory() as s:
        accepted = tools.ingest_document_tool(
            session=s, settings=settings, providers=None, session_factory=factory,
            ident=resolve_none(), content=_ZEPHYR_DOC.decode(), file_uri=None,
            title="zephyr-brief", brain=bname, source_note="agent research note", request=None)
    assert captured["mode"] == "auto"           # posture read server-side, not from a tool param
    assert accepted.review_required is False     # auto-write → no human gate

    # The job shows terminal 'done', NOT awaiting review.
    with factory() as s:
        status = tools.ingest_status_tool(session=s, ident=resolve_none(),
                                          job_id=accepted.job_id, brain=bname, request=None)
    assert status.status == "done"
    assert status.awaiting_review is False

    # UC3 — the entity the doc introduced is now retrievable via lookup_entity.
    with factory() as s:
        ent = tools.lookup_entity_tool(session=s, ident=resolve_none(), name="Zephyr",
                                       brain=bname, request=None, detail="concise")
    assert ent.entity.name == "Zephyr"
    assert any("2 million reads per second" in c.text for c in ent.claims)
    assert any(r.other_entity == "Acme" for r in ent.relationships)  # Acme ships Zephyr

    # UC1 — stoa_ask retrieves over the freshly-ingested doc; its citations reference the source.
    # (FakeLLM's answer text is canned, so we assert the citation provenance, which is derived
    # from REAL retrieval over the chunks/embeddings the ingest wrote.)
    with factory() as s:
        ans = tools.ask_tool(session=s, settings=settings, llm=llm, ident=resolve_none(),
                             question="How fast is Zephyr?", brain=bname, request=None)
    assert ans.citations, "ask should retrieve the freshly-ingested source"
    assert any("zephyr-brief" in c.source_title for c in ans.citations)
    # Each citation is self-describing — the stable brain_id (server-owned) + the display name.
    assert all(c.brain_id == str(bid) for c in ans.citations)
    assert all(c.brain_name == bname for c in ans.citations)


# --------------------------------------------------------------------------------------------------
# Flow 2 — the review gate actually blocks retrieval (the write-safety guarantee).
# --------------------------------------------------------------------------------------------------


def test_flow_review_gate_blocks_retrieval_until_commit(factory, monkeypatch):
    """auto_write OFF: an agent-ingested doc is STAGED (status=review, staged_plan set) and is NOT
    retrievable — lookup_entity for the staged entity raises not-found — until a HUMAN commits it
    via the real commit-job service path. After commit the entity becomes retrievable. This proves
    review-before-commit genuinely blocks retrieval: the guarantee that lets a user trust agent writes."""
    from stoa.mcp import tools
    from stoa.mcp.errors import MCPToolError
    from stoa.repository import create_brain
    from stoa.models import Source
    from stoa.ingest.runner import run_commit_job
    from stoa.api.routes.ingest import _create_job
    from stoa.providers.storage import get_storage

    settings = Settings(_env_file=None, storage_fs_root=_tmp())
    # Seed a brain with auto_write OFF (the default, curated posture).
    with factory() as s:
        b = create_brain(s, name="curated")
        s.commit()
        bname = b.name
    # Re-read in a fresh session so the DB server_default is observed (not the pre-commit Python
    # attribute): the default posture is agent writes stage for human review.
    with factory() as s:
        from stoa.models import Brain
        assert s.query(Brain).filter_by(name="curated").one().auto_write is False

    llm = FakeLLM(responses=[_zephyr_extraction_json()])
    dispatch, captured = _sync_dispatch_factory(factory, settings, llm)
    monkeypatch.setattr(tools, "_dispatch_ingest", dispatch)

    # The agent contributes. Real tool logic reads auto_write=False → mode="review".
    with factory() as s:
        accepted = tools.ingest_document_tool(
            session=s, settings=settings, providers=None, session_factory=factory,
            ident=resolve_none(), content=_ZEPHYR_DOC.decode(), file_uri=None,
            title="zephyr-brief", brain=bname, source_note="agent research note", request=None)
    assert captured["mode"] == "review"
    assert accepted.review_required is True

    source_id = captured["source_id"]

    # The Source is STAGED: status="review" with a staged_plan; nothing in the graph yet.
    with factory() as s:
        src = s.get(Source, source_id)
        assert src.status == "review" and src.staged_plan is not None
        from stoa.models import Node
        assert s.query(Node).filter_by(brain_id=src.brain_id).count() == 0  # graph empty pre-commit

    # ingest_status_tool reports awaiting_review=True (the human gate is visible to the agent).
    with factory() as s:
        status = tools.ingest_status_tool(session=s, ident=resolve_none(),
                                          job_id=accepted.job_id, brain=bname, request=None)
    assert status.awaiting_review is True

    # BLOCKED: lookup_entity for the staged entity is not-found — staged content isn't retrievable.
    with factory() as s:
        with pytest.raises(MCPToolError, match="No entity"):
            tools.lookup_entity_tool(session=s, ident=resolve_none(), name="Zephyr",
                                     brain=bname, request=None, detail="concise")

    # A HUMAN commits via the REAL commit-job service path (create the commit job, run it — the
    # same machinery the review-UI 'Approve' button drives).
    commit_job_id = _create_job(factory, brain_id=_brain_id(factory, source_id),
                                kind="commit", source_id=source_id)
    run_commit_job(session_factory=factory, settings=settings, storage=get_storage(settings),
                   llm=llm, job_id=commit_job_id, source_id=source_id,
                   exclude_entities=None, exclude_claims=None)

    # RETRIEVABLE now: the committed entity resolves + carries its claim; the source flipped to
    # ingested (staging cleared).
    with factory() as s:
        assert s.get(Source, source_id).status == "ingested"
        assert s.get(Source, source_id).staged_plan is None
        ent = tools.lookup_entity_tool(session=s, ident=resolve_none(), name="Zephyr",
                                       brain=bname, request=None, detail="concise")
    assert ent.entity.name == "Zephyr"
    assert any("2 million reads per second" in c.text for c in ent.claims)


def _brain_id(factory, source_id):
    """The brain that owns a staged source (the commit job authorizes/scopes to it)."""
    from stoa.models import Source
    with factory() as s:
        return s.get(Source, source_id).brain_id


# --------------------------------------------------------------------------------------------------
# Flow 3 — can't consult a brain you can't see (cross-tenant read isolation, end-to-end).
# --------------------------------------------------------------------------------------------------


def test_flow_cannot_consult_a_brain_you_cannot_see(db_session):
    from stoa.mcp import tools
    from stoa.mcp.errors import MCPToolError
    from stoa.models import Identity as IR
    from stoa.auth.identity import Identity
    owner = IR(subject="oidc|owner", email="o@x.io", is_owner=True); db_session.add(owner); db_session.flush()
    theirs = _brain(db_session, "theirs", owner_id=owner.id)
    db_session.add(IR(subject="oidc|stranger", email="s@x.io", is_owner=False)); db_session.flush()
    stranger = Identity(subject="oidc|stranger", email="s@x.io", is_owner=False, source="oidc")
    with pytest.raises(MCPToolError, match="not found"):
        tools.ask_tool(session=db_session, settings=None, llm=None, ident=stranger,
                       question="anything?", brain=str(theirs.id), request=None)


# --------------------------------------------------------------------------------------------------
# Red-team F2 — the MCP write/read primitives must not escape the storage root (path traversal).
# These drive the REAL `_dispatch_ingest` (no sync monkeypatch), so the full agent-controlled chains
# run: `title` → `_raw_key` → `storage.put`, and `file_uri` → `storage.get`. The FilesystemStorage
# guard rejects the traversal key BEFORE anything is written/read outside the brain's prefix, and the
# rejection surfaces synchronously from ingest_document_tool (the put happens before the pipeline
# thread starts). No LLM/pipeline runs — the guard fires first.
# --------------------------------------------------------------------------------------------------


def test_mcp_write_rejects_traversal_title(factory, tmp_path):
    """UC4 write primitive: an agent-controlled `title="../../../evil"` must NOT write outside the
    brain's storage prefix. The real dispatch builds `_raw_key(...)` from the title and calls
    storage.put — the guard rejects the `..`-bearing key, and nothing lands outside the root."""
    from stoa.mcp import tools
    from stoa.repository import create_brain

    root = tmp_path / "store"
    settings = Settings(_env_file=None, storage_fs_root=str(root))
    with factory() as s:
        b = create_brain(s, name="research"); b.auto_write = True; s.commit(); bname = b.name

    with factory() as s:
        with pytest.raises((ValueError, Exception)) as exc:
            tools.ingest_document_tool(
                session=s, settings=settings,
                providers={"storage": __import__("stoa.providers.storage", fromlist=["get_storage"]).get_storage(settings),
                           "llm": FakeLLM(responses=[""]),
                           "converter": __import__("stoa.providers.document", fromlist=["get_converter"]).get_converter(settings)},
                session_factory=factory, ident=resolve_none(),
                content="pwned payload", file_uri=None,
                title="../../../evil", brain=bname, source_note=None, request=None)
    # The guard raised (ValueError from FilesystemStorage) — not a silent write.
    assert "evil" in str(exc.value) or "storage key" in str(exc.value) or "traversal" in str(exc.value)
    # And no file named "evil*" escaped the store root anywhere above it.
    assert not (root.parent / "evil.md").exists()
    assert not (tmp_path / "evil.md").exists()


def test_mcp_read_rejects_traversal_file_uri(factory, tmp_path):
    """NEW read primitive: an agent-controlled `file_uri` that traverses out of the storage
    root must NOT read an arbitrary server-local file into a brain. We plant a REAL secret file as
    a sibling of the store root; pre-fix, `storage.get("../SECRET")` would read it (the arbitrary
    server-local-file-read primitive). The guard rejects the `..` key, so the tool surfaces a clean
    MCPToolError (`_dispatch_ingest` wraps the storage failure) and the secret never enters a brain."""
    from stoa.mcp import tools
    from stoa.mcp.errors import MCPToolError
    from stoa.repository import create_brain

    root = tmp_path / "store"
    root.mkdir()
    # A real, readable file OUTSIDE the store root — the exfiltration target.
    secret = tmp_path / "server_secret.txt"
    secret.write_bytes(b"BEDROCK_API_KEY=super-secret")

    settings = Settings(_env_file=None, storage_fs_root=str(root))
    with factory() as s:
        b = create_brain(s, name="research"); b.auto_write = True; s.commit(); bname = b.name

    with factory() as s:
        with pytest.raises(MCPToolError, match="Could not read file_uri"):
            tools.ingest_document_tool(
                session=s, settings=settings,
                providers={"storage": __import__("stoa.providers.storage", fromlist=["get_storage"]).get_storage(settings),
                           "llm": FakeLLM(responses=[""]),
                           "converter": __import__("stoa.providers.document", fromlist=["get_converter"]).get_converter(settings)},
                session_factory=factory, ident=resolve_none(),
                content=None, file_uri=f"../{secret.name}",
                title="benign", brain=bname, source_note=None, request=None)
