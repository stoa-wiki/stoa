"""System-level matrix — the WHOLE entity-resolution / consolidation / review machinery.

The per-task tests (test_ingest_reconcile.py, test_ingest_pipeline.py) prove each change in
ISOLATION. This file is the consolidated, ELABORATE behavioral matrix that exercises the resolution
→ consolidation → review pipeline as a SYSTEM — including the deterministic paths that did NOT
change (a regression guard for the core mechanic) plus explicit TEETH for the two critical
guards (the commit-time re-resolve and the per-brain advisory lock).

What the entity-resolution work shipped, and where each is proven here:
  Part A — analyze-time entity embedding frozen on ReconciledNode.embedding (review only).
           → TestEmbeddingFreezeEquivalence, TestFuzzyCandidates.
  Part B — _commit re-resolves each plan-"new" node against the LIVE graph (_match_name_or_alias)
           → merge into a sibling instead of duplicating; reuses the frozen embedding.
           → TestCrossFileConsolidationReview, TestCrossFileConsolidationAutoAndConcurrency.
  Part C — refresh_preview / get_staged_plan(settings=) — non-mutating live re-resolution.
           → TestCrossFileConsolidationReview::test_honest_preview_*.
  Part D — brain_commit_lock (advisory, xact-scoped) as the first stmt of _commit.
           → TestCrossFileConsolidationAutoAndConcurrency (positive + lock-load-bearing teeth).
  Part E — merged_from_siblings on IngestDigest.
           → TestDigestHonesty.

Every test carries an explicit real-pg17 assertion. `db_session` is a real Postgres; the
concurrency tests open a SECOND engine on the same `pg_url` and drive threads with timeouts so a
lock regression fails LOUD instead of hanging the suite.
"""
import json
import math
import threading
import uuid

from stoa.config import Settings
from stoa.ingest.pipeline import (
    ingest, commit_staged, _commit, get_staged_plan, refresh_preview)
from stoa.ingest.reconcile import reconcile, _match_name_or_alias
from stoa.ingest.schemas import (
    ExtractionResult, ExtractedEntity, ExtractedRelationship, ExtractedClaim,
    ReconciledNode, PlannedClaim, PlannedEdge, WritePlan)
from stoa.models import Node, Claim, Edge, Page, Source
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain

EMBED_DIM = 1024  # local fixture dim; matches FakeLLM's default embedding size


def _settings(**kw):
    return Settings(_env_file=None, **kw)


# ---- controlled-vector helpers (mirrors test_ingest_reconcile.py) ---------------------------
def _unit_e0() -> list[float]:
    v = [0.0] * EMBED_DIM
    v[0] = 1.0
    return v


def _vec_at_distance(d: float) -> list[float]:
    """A unit vector whose cosine distance to _unit_e0() is exactly d (in span(e0, e1))."""
    cos = 1.0 - d
    sin = math.sqrt(max(0.0, 1.0 - cos * cos))
    v = [0.0] * EMBED_DIM
    v[0], v[1] = cos, sin
    return v


class _FixedEmbedLLM(FakeLLM):
    """FakeLLM whose embed() always returns a controlled vector, so resolution-threshold tests
    can construct an exact cosine distance (hash embeddings can't land on 0.15)."""

    def __init__(self, vec: list[float], responses=None):
        super().__init__(responses=responses or [])
        self._vec = vec

    def embed(self, text: str) -> list[float]:
        return self._vec


class _EmbedSpyLLM(FakeLLM):
    """Records every text embed() was asked for, so a test can prove a FROZEN vector was reused
    rather than re-embedded."""

    def __init__(self, vec, responses=None):
        super().__init__(responses=responses or [])
        self._vec = vec
        self.embed_texts: list[str] = []

    def embed(self, text: str) -> list[float]:
        self.embed_texts.append(text)
        return self._vec


# ---- scaffolding: stage a review-mode source / build plans / review Source rows -------------
def _entity_extraction(name, *, type_="org", summary="", claim=None, rels=None):
    return {
        "entities": [{"name": name, "type": type_, "summary": summary}],
        "relationships": rels or [],
        "claims": ([{"entity": name, "text": claim}] if claim else []),
    }


def _stage_review(db_session, tmp_path, brain_id, extraction_dict, *, filename,
                  raw=b"content bytes"):
    """Ingest an extraction in review mode; return the staged source id. Uses the real pipeline
    (denoise off → the single scripted response is the extraction JSON)."""
    settings = _settings(storage_fs_root=str(tmp_path))
    result = ingest(
        session=db_session, settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[json.dumps(extraction_dict)]),
        brain_id=brain_id, filename=filename, raw_bytes=raw,
        context_note="notes", denoise=False, mode="review",
    )
    return result.source_id


def _review_source(db_session, brain_id, title="t"):
    """A bare status='review' Source row for direct _commit() drive tests."""
    src = Source(brain_id=brain_id, title=title, storage_uri="mem://x", status="review")
    db_session.add(src); db_session.flush()
    return src


def _plan(name, *, type_="org", summary="", existing_id=None, claim=None, vec=None):
    node = ReconciledNode(name=name, type=type_, summary=summary, existing_id=existing_id)
    if vec is not None:
        node.embedding = vec
    claims = [PlannedClaim(entity_name=name, text=claim)] if claim else []
    return WritePlan(nodes=[node], edges=[], claims=claims)


# =============================================================================================
# (1) Deterministic resolution — REGRESSION GUARD (behavior that did NOT change)
# =============================================================================================
class TestDeterministicResolution:
    def test_exact_name_match_case_insensitive_reuses_node(self, db_session):
        # "globex" resolves to existing "Globex" → reuse, no duplicate.
        b = create_brain(db_session, name="B"); db_session.flush()
        existing = Node(brain_id=b.id, name="Globex", type="org"); db_session.add(existing)
        db_session.flush()
        extraction = ExtractionResult(entities=[ExtractedEntity(name="globex", type="org")])
        plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]), settings=_settings())
        node = next(n for n in plan.nodes if n.name.lower() == "globex")
        assert node.existing_id == existing.id            # reused, not planned new
        assert node.candidates == []                      # exact hit short-circuits fuzzy work

    def test_alias_match_resolves_to_alias_owner(self, db_session):
        # An entity whose name == a learned alias resolves to the alias owner (aliases lowercased).
        b = create_brain(db_session, name="B"); db_session.flush()
        owner = Node(brain_id=b.id, name="Globex", type="org", aliases=["gbx"])
        db_session.add(owner); db_session.flush()
        extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
        plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]), settings=_settings())
        gbx = next(n for n in plan.nodes if n.name == "GBX")
        assert gbx.existing_id == owner.id
        assert gbx.candidates == []

    def test_no_match_creates_new_node_with_type_and_summary(self, db_session):
        # No exact/alias hit → a genuinely new node carrying the entity's type + summary.
        b = create_brain(db_session, name="B"); db_session.flush()
        src = _review_source(db_session, b.id)
        extraction = ExtractionResult(
            entities=[ExtractedEntity(name="Initech", type="org", summary="stapler shop")])
        plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]), settings=_settings())
        initech = next(n for n in plan.nodes if n.name == "Initech")
        assert initech.existing_id is None
        _commit(db_session, _settings(), FakeLLM(responses=[]), b.id, src, [], plan, page_drafts=[])
        written = db_session.query(Node).filter_by(brain_id=b.id, name="Initech").one()
        assert written.type == "org" and written.summary == "stapler shop"

    def test_within_extraction_dedup_keeps_first_seen_display_name(self, db_session):
        # Two mentions "Acme"/"ACME" in ONE extraction → ONE ReconciledNode; first-seen display
        # name ("Acme") preserved (the ensure/canon behavior); the later summary fills a blank.
        b = create_brain(db_session, name="B"); db_session.flush()
        extraction = ExtractionResult(entities=[
            ExtractedEntity(name="Acme", type="org", summary=""),
            ExtractedEntity(name="ACME", type="org", summary="the coyote supplier"),
        ])
        plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]), settings=_settings())
        acme_nodes = [n for n in plan.nodes if n.name.lower() == "acme"]
        assert len(acme_nodes) == 1                       # collapsed to one
        assert acme_nodes[0].name == "Acme"               # first-seen casing wins
        assert acme_nodes[0].summary == "the coyote supplier"  # later non-empty summary filled in


# =============================================================================================
# (2) Fuzzy candidates — REVIEW MODE ONLY
# =============================================================================================
class TestFuzzyCandidates:
    def test_review_mode_attaches_candidates_and_freezes_embedding(self, db_session):
        # compute_candidates=True: a no-exact-hit entity gets vector candidates AND the frozen
        # analyze-time embedding is stored (len EMBED_DIM) for commit/preview reuse (Part A).
        b = create_brain(db_session, name="B"); db_session.flush()
        target = Node(brain_id=b.id, name="Globex", type="org", embedding=_unit_e0())
        db_session.add(target); db_session.flush()
        extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
        plan = reconcile(db_session, b.id, extraction, _FixedEmbedLLM(_vec_at_distance(0.05)),
                         settings=_settings(), compute_candidates=True)
        gbx = next(n for n in plan.nodes if n.name == "GBX")
        assert [c.node_id for c in gbx.candidates] == [target.id]
        assert gbx.embedding is not None and len(gbx.embedding) == EMBED_DIM

    def test_auto_mode_does_no_fuzzy_work_and_freezes_nothing(self, db_session):
        # compute_candidates=False (auto): NO candidates, NO frozen embedding, even with a near node.
        b = create_brain(db_session, name="B"); db_session.flush()
        db_session.add(Node(brain_id=b.id, name="Globex", type="org", embedding=_unit_e0()))
        db_session.flush()
        extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
        plan = reconcile(db_session, b.id, extraction, _FixedEmbedLLM(_vec_at_distance(0.02)),
                         settings=_settings(), compute_candidates=False)
        gbx = next(n for n in plan.nodes if n.name == "GBX")
        assert gbx.existing_id is None and gbx.candidates == []
        assert gbx.suggested_existing_id is None and gbx.embedding is None

    def test_autoaccept_preselects_and_suggest_distance_drops(self, db_session):
        # Within autoaccept (0.10) → candidate + pre-selected suggestion; beyond suggest (0.25) →
        # no candidate at all. One test, two brains, to exercise both thresholds via the same seam.
        settings = _settings()
        # near → pre-selected
        b1 = create_brain(db_session, name="B1"); db_session.flush()
        t1 = Node(brain_id=b1.id, name="Globex", type="org", embedding=_unit_e0())
        db_session.add(t1); db_session.flush()
        near = reconcile(db_session, b1.id,
                         ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")]),
                         _FixedEmbedLLM(_vec_at_distance(0.05)), settings=settings,
                         compute_candidates=True)
        gbx_near = next(n for n in near.nodes if n.name == "GBX")
        assert [c.node_id for c in gbx_near.candidates] == [t1.id]
        assert gbx_near.suggested_existing_id == t1.id     # within autoaccept → pre-selected

        # far → dropped entirely
        b2 = create_brain(db_session, name="B2"); db_session.flush()
        db_session.add(Node(brain_id=b2.id, name="Globex", type="org", embedding=_unit_e0()))
        db_session.flush()
        far = reconcile(db_session, b2.id,
                        ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")]),
                        _FixedEmbedLLM(_vec_at_distance(0.40)), settings=settings,
                        compute_candidates=True)
        gbx_far = next(n for n in far.nodes if n.name == "GBX")
        assert gbx_far.candidates == [] and gbx_far.suggested_existing_id is None

    def test_fuzzy_suggestion_never_sets_existing_id_and_only_merges_when_confirmed(self, db_session):
        # existing_id is NEVER set by a fuzzy candidate — only exact/alias. A fuzzy hit stays a
        # SUGGESTION: committing WITHOUT confirming it creates a separate node (no auto-merge);
        # only a confirmed `merges=` folds it into the target.
        b = create_brain(db_session, name="B"); db_session.flush()
        target = Node(brain_id=b.id, name="Globex", type="org", summary="",
                      embedding=_unit_e0())
        db_session.add(target); db_session.flush()
        src = _review_source(db_session, b.id)
        plan = reconcile(db_session, b.id,
                         ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org",
                                                                    summary="ticketing")]),
                         _FixedEmbedLLM(_vec_at_distance(0.05)), settings=_settings(),
                         compute_candidates=True)
        gbx = next(n for n in plan.nodes if n.name == "GBX")
        assert gbx.existing_id is None                     # fuzzy never sets existing_id …
        assert gbx.suggested_existing_id == target.id      # … only a suggestion
        # Commit WITHOUT confirming the merge → GBX becomes its own node (suggestion ≠ merge).
        _commit(db_session, _settings(), _FixedEmbedLLM(_vec_at_distance(0.05)), b.id, src, [],
                plan, page_drafts=[], merges={})
        assert db_session.query(Node).filter_by(brain_id=b.id).count() == 2  # Globex + GBX


# =============================================================================================
# (3) Cross-file consolidation — the CORE (review mode, the deterministic bug)
# =============================================================================================
class TestCrossFileConsolidationReview:
    def test_two_files_plan_new_globex_commit_dedups_to_one(self, db_session, tmp_path):
        # Two files both extract "Globex", both staged against the EMPTY graph (both plan it NEW).
        # Commit file 1, then file 2 → exactly ONE "Globex"; file 2's claim attaches to it; file
        # 2's committed digest reports merged_from_siblings == 1 (Part B + Part E).
        b = create_brain(db_session, name="B"); db_session.flush()
        s1 = _stage_review(db_session, tmp_path, b.id,
                           _entity_extraction("Globex", claim="Globex shipped in Q1"),
                           filename="f1.txt")
        s2 = _stage_review(db_session, tmp_path, b.id,
                           _entity_extraction("Globex", claim="Globex had an outage in May"),
                           filename="f2.txt")
        settings = _settings()
        commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                      source_id=s1, merges={})
        r2 = commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                           source_id=s2, merges={})
        globex = db_session.query(Node).filter_by(brain_id=b.id, name="Globex").all()
        assert len(globex) == 1                            # merged, not duplicated
        # BOTH files' claims live on the single surviving node …
        assert db_session.query(Claim).filter_by(node_id=globex[0].id).count() == 2
        assert r2.digest.merged_from_siblings == 1         # Part E surfaces the silent dedup

    def test_alias_learned_by_file1_resolves_file2_new_node_at_commit(self, db_session, tmp_path):
        # Mode-2 (fixed): a Globex node exists; file 1 CONFIRMS GBX→Globex (learns alias "gbx");
        # file 2 was staged "GBX" as NEW (before the alias existed) → its COMMIT re-resolves via
        # the freshly-learned alias into Globex, not a duplicate.
        b = create_brain(db_session, name="B"); db_session.flush()
        globex = Node(brain_id=b.id, name="Globex", type="org"); db_session.add(globex)
        db_session.flush()
        s1 = _stage_review(db_session, tmp_path, b.id,
                           _entity_extraction("GBX", claim="GBX shipped"), filename="f1.txt")
        s2 = _stage_review(db_session, tmp_path, b.id,
                           _entity_extraction("GBX", claim="GBX had an outage"), filename="f2.txt")
        settings = _settings()
        # file 1: confirmed fuzzy merge → learns alias "gbx" on Globex.
        commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                      source_id=s1, merges={"GBX": str(globex.id)})
        assert "gbx" in (db_session.get(Node, globex.id).aliases or [])
        # file 2: no explicit merge → Part-B re-resolve hits the learned alias → merges silently.
        r2 = commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                           source_id=s2, merges={})
        assert db_session.query(Node).filter_by(brain_id=b.id).count() == 1  # only Globex
        assert r2.digest.merged_from_siblings == 1

    def test_honest_preview_shows_update_and_is_non_mutating(self, db_session, tmp_path):
        # Part C: file staged "Globex" NEW; a sibling then creates "Globex". Opening the review
        # (get_staged_plan with settings) must show it as an UPDATE (existing_id set) — the "N new"
        # badge stops lying — WITHOUT mutating the frozen source.staged_plan JSONB.
        b = create_brain(db_session, name="B"); db_session.flush()
        sid = _stage_review(db_session, tmp_path, b.id,
                            _entity_extraction("Globex", claim="c"), filename="f.txt")
        raw_before = db_session.get(Source, sid).staged_plan["plan"]
        assert next(n for n in raw_before["nodes"] if n["name"] == "Globex")["existing_id"] is None

        sibling = Node(brain_id=b.id, name="Globex", type="org"); db_session.add(sibling)
        db_session.flush()

        preview = get_staged_plan(session=db_session, source_id=sid, settings=_settings())
        pg = next(n for n in preview.nodes if n.name == "Globex")
        assert pg.existing_id == sibling.id                # now shown as an update (is_new False)
        assert pg.candidates == []                         # exact hit clears fuzzy suggestions
        # The frozen extraction is UNCHANGED — preview is display-only.
        raw_after = db_session.get(Source, sid).staged_plan["plan"]
        assert next(n for n in raw_after["nodes"]
                    if n["name"] == "Globex")["existing_id"] is None

    def test_honest_preview_offers_fuzzy_sibling_as_candidate(self, db_session, tmp_path):
        # Part C, the fuzzy arm: a sibling created a near-but-not-exact node after staging. The
        # live preview re-resolves the FROZEN embedding against the current graph and offers that
        # sibling as a merge candidate — again without mutating staged_plan.
        b = create_brain(db_session, name="B"); db_session.flush()
        # Stage "GBX" NEW with a controlled frozen embedding (empty graph at analyze).
        sid = _stage_review_fixed_vec(db_session, tmp_path, b.id, name="GBX",
                                      vec=_unit_e0(), filename="f.txt")
        # A sibling near vector appears AFTER staging.
        sibling = Node(brain_id=b.id, name="Globex", type="org",
                       embedding=_vec_at_distance(0.05))
        db_session.add(sibling); db_session.flush()
        preview = refresh_preview(db_session, b.id,
                                  WritePlan.model_validate(
                                      db_session.get(Source, sid).staged_plan["plan"]),
                                  settings=_settings())
        gbx = next(n for n in preview.nodes if n.name == "GBX")
        assert gbx.existing_id is None                     # still new (no exact/alias hit) …
        assert [c.node_id for c in gbx.candidates] == [sibling.id]  # … but sibling offered


def _stage_review_fixed_vec(db_session, tmp_path, brain_id, *, name, vec, filename):
    """Stage an entity in review mode but force a controlled frozen embedding (so the fuzzy-preview
    arm has a known query vector). Uses _FixedEmbedLLM for both the pipeline's embeds."""
    settings = _settings(storage_fs_root=str(tmp_path))
    result = ingest(
        session=db_session, settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=_FixedEmbedLLM(vec, responses=[json.dumps(_entity_extraction(name, claim="c"))]),
        brain_id=brain_id, filename=filename, raw_bytes=b"content",
        context_note="notes", denoise=False, mode="review",
    )
    return result.source_id


# =============================================================================================
# (4) Cross-file consolidation — AUTO + CONCURRENCY (Part D)
# =============================================================================================
class TestCrossFileConsolidationAutoAndConcurrency:
    def test_auto_sequential_second_file_sees_committed_node(self, db_session, tmp_path):
        # The OSS API path: file 1 auto-commits BEFORE file 2 analyzes → file 2's reconcile sees the
        # committed node (exact name match → update, not a silent Part-B merge), so no duplicate.
        b = create_brain(db_session, name="B"); db_session.flush()
        settings = _settings(storage_fs_root=str(tmp_path))

        def run(fname, claim):
            return ingest(
                session=db_session, settings=settings,
                storage=FilesystemStorage(root=str(tmp_path)),
                converter=MarkItDownConverter(),
                llm=FakeLLM(responses=[json.dumps(_entity_extraction("Acme", claim=claim))]),
                brain_id=b.id, filename=fname, raw_bytes=b"x",
                context_note="n", denoise=False, mode="auto")

        run("f1.txt", "Acme shipped in Q1")
        r2 = run("f2.txt", "Acme had an outage")
        assert db_session.query(Node).filter_by(brain_id=b.id, name="Acme").count() == 1
        assert r2.digest.updated_entities == 1             # a plain update, not a silent merge
        assert r2.digest.merged_from_siblings == 0

    def test_concurrent_commits_serialize_to_one_node_WITH_lock(self, pg_url):
        # Part D positive: two independent sessions (two engines on ONE pg17) both commit a plan
        # marking "Acme" NEW into the SAME brain THROUGH _commit. brain_commit_lock serializes them:
        # B blocks until A commits, then B's Part-B re-resolve sees A's Acme and merges → ONE node.
        from sqlalchemy import create_engine, text
        from sqlalchemy.orm import Session
        from stoa.models import Base

        engine_a = create_engine(pg_url, future=True)
        engine_b = create_engine(pg_url, future=True)
        with engine_a.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.drop_all(engine_a)
        Base.metadata.create_all(engine_a)
        settings = _settings()
        with Session(engine_a) as s:
            s.begin(); b = create_brain(s, name="B"); s.commit(); bid = b.id

        a_in_critical = threading.Event()
        a_may_commit = threading.Event()
        b_done = threading.Event()
        errors: dict[str, BaseException] = {}

        def worker_a():
            try:
                with Session(engine_a) as sa:
                    sa.begin()
                    src = _review_source(sa, bid, "a")
                    _commit(sa, settings, FakeLLM(responses=[]), bid, src, [], _plan("Acme"),
                            page_drafts=[])
                    a_in_critical.set()
                    a_may_commit.wait(timeout=10)
                    sa.commit()
            except BaseException as exc:  # noqa: BLE001
                errors["a"] = exc
                a_in_critical.set()

        def worker_b():
            try:
                with Session(engine_b) as sb:
                    sb.begin()
                    src = _review_source(sb, bid, "b")
                    _commit(sb, settings, FakeLLM(responses=[]), bid, src, [], _plan("Acme"),
                            page_drafts=[])  # BLOCKS on brain_commit_lock until A commits
                    sb.commit()
            except BaseException as exc:  # noqa: BLE001
                errors["b"] = exc
            finally:
                b_done.set()

        ta = threading.Thread(target=worker_a); ta.start()
        assert a_in_critical.wait(timeout=8), "worker A never entered the critical section"
        assert "a" not in errors, f"worker A failed: {errors.get('a')!r}"
        tb = threading.Thread(target=worker_b); tb.start()
        assert not b_done.wait(timeout=1.5), "B committed while A held the lock — not serializing"
        a_may_commit.set()
        assert b_done.wait(timeout=10), "B never finished after A released the lock"
        ta.join(timeout=10); tb.join(timeout=10)
        assert not errors, f"worker(s) failed: {errors}"
        with Session(engine_a) as s:
            acme = s.query(Node).filter_by(brain_id=bid, name="Acme").all()
            assert len(acme) == 1, f"expected exactly one Acme, got {len(acme)}"
        engine_a.dispose(); engine_b.dispose()

    def test_concurrent_new_inserts_WITHOUT_lock_duplicate_TEETH(self, pg_url):
        # TEETH (approach (b)): the advisory lock is load-bearing. This CONTROL reproduces exactly
        # what _commit's Part-B re-resolve does (match name/alias, then insert if no hit) on two
        # concurrent sessions but WITHOUT taking brain_commit_lock. Both read the empty graph
        # BEFORE either commits, both find no "Acme", both insert → TWO nodes. That is the bug the
        # lock prevents: the sibling positive test runs this SAME scenario THROUGH _commit (which
        # DOES lock) and gets exactly ONE. Two nodes here + one there = the lock is what closes the
        # race (no production code was changed to prove this — it's a raw-session control).
        from sqlalchemy import create_engine, text
        from sqlalchemy.orm import Session
        from stoa.models import Base

        engine_a = create_engine(pg_url, future=True)
        engine_b = create_engine(pg_url, future=True)
        with engine_a.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.drop_all(engine_a)
        Base.metadata.create_all(engine_a)
        with Session(engine_a) as s:
            s.begin(); b = create_brain(s, name="B"); s.commit(); bid = b.id

        both_read = threading.Event()
        a_read = threading.Event(); b_read = threading.Event()
        a_done = threading.Event(); b_done = threading.Event()
        errors: dict[str, BaseException] = {}

        def worker(engine, read_evt, done_evt, key):
            try:
                with Session(engine) as s:
                    s.begin()
                    # NO brain_commit_lock here — mirror Part-B's match-then-insert unguarded.
                    live = _match_name_or_alias(s, bid, "Acme")
                    read_evt.set()
                    both_read.wait(timeout=10)     # ensure BOTH read before EITHER inserts/commits
                    if live is None:
                        s.add(Node(brain_id=bid, name="Acme", type="org"))
                    s.commit()
            except BaseException as exc:  # noqa: BLE001
                errors[key] = exc
            finally:
                done_evt.set()

        ta = threading.Thread(target=worker, args=(engine_a, a_read, a_done, "a"))
        tb = threading.Thread(target=worker, args=(engine_b, b_read, b_done, "b"))
        ta.start(); tb.start()
        assert a_read.wait(timeout=8) and b_read.wait(timeout=8), "workers never read the graph"
        both_read.set()                            # release both to insert+commit concurrently
        assert a_done.wait(timeout=10) and b_done.wait(timeout=10), "workers never finished"
        ta.join(timeout=10); tb.join(timeout=10)
        assert not errors, f"worker(s) failed: {errors}"
        with Session(engine_a) as s:
            acme = s.query(Node).filter_by(brain_id=bid, name="Acme").all()
            # Without serialization the deterministic re-resolve is defeated → DUPLICATE.
            assert len(acme) == 2, f"expected the unguarded race to duplicate, got {len(acme)}"
        engine_a.dispose(); engine_b.dispose()


# =============================================================================================
# (5) Merge mechanics — CONFIRMED merges=
# =============================================================================================
class TestMergeMechanics:
    def test_confirmed_merge_reuses_target_learns_alias_copies_empty_summary(self, db_session):
        # A confirmed merge reuses the target node, learns the variant as a lowercased alias, copies
        # the summary only when the target's is empty, and creates NO new node.
        b = create_brain(db_session, name="B"); db_session.flush()
        target = Node(brain_id=b.id, name="Globex", type="org", summary="")
        db_session.add(target); db_session.flush()
        src = _review_source(db_session, b.id)
        plan = _plan("GBX", summary="ticketing", claim="GBX had an outage")
        _commit(db_session, _settings(), FakeLLM(responses=[]), b.id, src, [], plan,
                page_drafts=[], merges={"GBX": str(target.id)})
        assert db_session.query(Node).filter_by(brain_id=b.id).count() == 1   # no new node
        refreshed = db_session.get(Node, target.id)
        assert "gbx" in (refreshed.aliases or [])                             # alias learned
        assert refreshed.summary == "ticketing"                              # empty summary filled
        assert db_session.query(Claim).filter_by(node_id=target.id).count() == 1  # claim on target

    def test_confirmed_merge_does_not_overwrite_existing_summary(self, db_session):
        # When the target already has a summary, the merged variant's summary must NOT overwrite it.
        b = create_brain(db_session, name="B"); db_session.flush()
        target = Node(brain_id=b.id, name="Globex", type="org", summary="the original blurb")
        db_session.add(target); db_session.flush()
        src = _review_source(db_session, b.id)
        plan = _plan("GBX", summary="ticketing")
        _commit(db_session, _settings(), FakeLLM(responses=[]), b.id, src, [], plan,
                page_drafts=[], merges={"GBX": str(target.id)})
        assert db_session.get(Node, target.id).summary == "the original blurb"

    def test_merge_target_vanished_falls_through_to_create(self, db_session):
        # Rare: the confirmed target no longer exists → fall through to CREATE the node (no data
        # loss — the entity + its claim are still written rather than silently dropped).
        b = create_brain(db_session, name="B"); db_session.flush()
        src = _review_source(db_session, b.id)
        plan = _plan("GBX", summary="ticketing", claim="GBX had an outage")
        _commit(db_session, _settings(), FakeLLM(responses=[]), b.id, src, [], plan,
                page_drafts=[], merges={"GBX": str(uuid.uuid4())})  # target id doesn't exist
        gbx = db_session.query(Node).filter_by(brain_id=b.id, name="GBX").one()
        assert db_session.query(Claim).filter_by(node_id=gbx.id).count() == 1

    def test_merged_entity_edges_and_claims_attach_to_target(self, db_session):
        # Edges/claims of the merged entity attach to the TARGET id (not a phantom for the variant).
        b = create_brain(db_session, name="B"); db_session.flush()
        target = Node(brain_id=b.id, name="Globex", type="org", summary="")
        db_session.add(target); db_session.flush()
        src = _review_source(db_session, b.id)
        plan = WritePlan(
            nodes=[ReconciledNode(name="GBX", type="org", summary="ticketing"),
                   ReconciledNode(name="Widget", type="product", summary="")],
            edges=[PlannedEdge(source_name="GBX", target_name="Widget", relation="makes")],
            claims=[PlannedClaim(entity_name="GBX", text="GBX had an outage")])
        _commit(db_session, _settings(), FakeLLM(responses=[]), b.id, src, [], plan,
                page_drafts=[], merges={"GBX": str(target.id)})
        edge = db_session.query(Edge).filter_by(brain_id=b.id, relation="makes").one()
        assert edge.src_node_id == target.id               # edge origin is the target, not a dup
        assert db_session.query(Claim).filter_by(node_id=target.id).count() == 1


# =============================================================================================
# (6) Edges + claims consolidation
# =============================================================================================
class TestEdgesAndClaimsConsolidation:
    def test_edge_dedup_across_files_links_survivor_not_fragment(self, db_session, tmp_path):
        # Two files each assert Alice works_at Acme. After both commit: exactly one edge (dedup on
        # src/dst/relation) between the SINGLE Alice and SINGLE Acme — linked, not fragmented.
        b = create_brain(db_session, name="B"); db_session.flush()
        settings = _settings(storage_fs_root=str(tmp_path))
        extraction = {
            "entities": [{"name": "Alice", "type": "person", "summary": ""},
                         {"name": "Acme", "type": "org", "summary": ""}],
            "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
            "claims": [],
        }

        def run(fname):
            return ingest(session=db_session, settings=settings,
                          storage=FilesystemStorage(root=str(tmp_path)),
                          converter=MarkItDownConverter(),
                          llm=FakeLLM(responses=[json.dumps(extraction)]),
                          brain_id=b.id, filename=fname, raw_bytes=b"x",
                          context_note="n", denoise=False, mode="auto")

        run("f1.txt"); run("f2.txt")
        assert db_session.query(Node).filter_by(brain_id=b.id).count() == 2      # Alice + Acme
        assert db_session.query(Edge).filter_by(brain_id=b.id).count() == 1      # edge deduped

    def test_cross_file_merge_reattaches_edge_to_surviving_node(self, db_session, tmp_path):
        # Both files staged NEW (empty graph) with the SAME edge. Commit file 1 (creates the edge),
        # then file 2 (Part-B merges both endpoints into file 1's nodes) → the edge is deduped onto
        # the survivors, never fragmented across duplicate endpoints.
        b = create_brain(db_session, name="B"); db_session.flush()
        extraction = {
            "entities": [{"name": "Alice", "type": "person", "summary": ""},
                         {"name": "Acme", "type": "org", "summary": ""}],
            "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
            "claims": [],
        }
        s1 = _stage_review(db_session, tmp_path, b.id, extraction, filename="f1.txt")
        s2 = _stage_review(db_session, tmp_path, b.id, extraction, filename="f2.txt")
        settings = _settings()
        commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                      source_id=s1, merges={})
        commit_staged(session=db_session, settings=settings, llm=FakeLLM(responses=[]),
                      source_id=s2, merges={})
        assert db_session.query(Node).filter_by(brain_id=b.id).count() == 2
        edges = db_session.query(Edge).filter_by(brain_id=b.id).all()
        assert len(edges) == 1
        alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
        acme = db_session.query(Node).filter_by(brain_id=b.id, name="Acme").one()
        assert edges[0].src_node_id == alice.id and edges[0].dst_node_id == acme.id

    def test_claim_supersession_marks_old_and_inserts_new(self, db_session):
        # Regression guard (unchanged behavior): a claim with contradicts_existing_id supersedes the
        # old one (status→superseded, superseded_at set) and inserts the new active claim.
        b = create_brain(db_session, name="B"); db_session.flush()
        node = Node(brain_id=b.id, name="Globex", type="org"); db_session.add(node)
        db_session.flush()
        old = Claim(brain_id=b.id, node_id=node.id, text="Globex launched in 2019", status="active")
        db_session.add(old); db_session.flush()
        # reconcile: Globex is an exact hit → the contradiction check runs (FakeLLM says CONTRADICTS).
        # Pre-filter OFF: the plain hash embedder is non-semantic, so this regression guard exercises
        # the exhaustive check (the G2 pre-filter itself is covered in test_ingest_reconcile.py).
        extraction = ExtractionResult(
            entities=[ExtractedEntity(name="Globex", type="org")],
            claims=[ExtractedClaim(entity="Globex", text="Globex launched in 2020")])
        plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=["CONTRADICTS"]),
                         settings=_settings(reconcile_contradiction_prefilter=False))
        assert plan.claims[0].contradicts_existing_id == old.id
        src = _review_source(db_session, b.id)
        _commit(db_session, _settings(), FakeLLM(responses=[]), b.id, src, [], plan, page_drafts=[])
        refreshed_old = db_session.get(Claim, old.id)
        assert refreshed_old.status == "superseded" and refreshed_old.superseded_at is not None
        active = db_session.query(Claim).filter_by(node_id=node.id, status="active").all()
        assert [c.text for c in active] == ["Globex launched in 2020"]


# =============================================================================================
# (7) Digest honesty (Part E)
# =============================================================================================
class TestDigestHonesty:
    def test_digest_new_and_updated_reflect_the_plan(self, db_session, tmp_path):
        # new_entities/updated_entities mirror the plan's analyze-time verdict: one existing entity
        # (Alice) → update, one unseen (Bob) → new.
        b = create_brain(db_session, name="B"); db_session.flush()
        db_session.add(Node(brain_id=b.id, name="Alice", type="person")); db_session.flush()
        extraction = {"entities": [{"name": "Alice", "type": "person", "summary": ""},
                                   {"name": "Bob", "type": "person", "summary": ""}],
                      "relationships": [], "claims": []}
        sid = _stage_review(db_session, tmp_path, b.id, extraction, filename="f.txt")
        r = commit_staged(session=db_session, settings=_settings(), llm=FakeLLM(responses=[]),
                          source_id=sid, merges={})
        assert r.digest.new_entities == 1 and r.digest.updated_entities == 1
        assert r.digest.merged_from_siblings == 0          # a plain update is not a silent merge

    def test_merged_from_siblings_counts_only_silent_merges(self, db_session, tmp_path):
        # merged_from_siblings counts plan-"new" nodes silently folded into a sibling's node; it is
        # 0 for a clean commit into an empty brain and 1 when a sibling appeared between analyze +
        # commit. (true-new = new_entities - merged_from_siblings is the frontend's job.)
        b = create_brain(db_session, name="B"); db_session.flush()
        # clean → 0
        clean_sid = _stage_review(db_session, tmp_path, b.id,
                                  _entity_extraction("Zeta", claim="c"), filename="clean.txt")
        clean = commit_staged(session=db_session, settings=_settings(), llm=FakeLLM(responses=[]),
                              source_id=clean_sid, merges={})
        assert clean.digest.merged_from_siblings == 0
        # staged NEW, sibling appears before commit → 1
        sid = _stage_review(db_session, tmp_path, b.id,
                            _entity_extraction("Globex", claim="c"), filename="g.txt")
        db_session.add(Node(brain_id=b.id, name="Globex", type="org")); db_session.flush()
        merged = commit_staged(session=db_session, settings=_settings(), llm=FakeLLM(responses=[]),
                               source_id=sid, merges={})
        assert merged.digest.merged_from_siblings == 1
        assert merged.digest.new_entities == 1             # the PLAN still called it new (raw field)


# =============================================================================================
# (8) Idempotency / re-ingest
# =============================================================================================
class TestIdempotency:
    def test_reingest_same_file_upserts_page_and_does_not_duplicate_nodes(self, db_session, tmp_path):
        # Re-ingesting the same file resolves both entities by exact name (no new nodes) and upserts
        # each entity page by path (kind=entity), rather than creating duplicate nodes or pages.
        b = create_brain(db_session, name="B"); db_session.flush()
        settings = _settings(storage_fs_root=str(tmp_path))
        extraction = {"entities": [{"name": "Alice", "type": "person", "summary": ""},
                                   {"name": "Acme", "type": "org", "summary": ""}],
                      "relationships": [], "claims": []}

        def run():
            return ingest(session=db_session, settings=settings,
                          storage=FilesystemStorage(root=str(tmp_path)),
                          converter=MarkItDownConverter(),
                          llm=FakeLLM(responses=[json.dumps(extraction)]),
                          brain_id=b.id, filename="notes.txt", raw_bytes=b"Alice at Acme.",
                          context_note="n", denoise=False, mode="auto")

        run(); run()   # ingest twice
        assert db_session.query(Node).filter_by(brain_id=b.id).count() == 2      # no duplicate nodes
        entity_pages = db_session.query(Page).filter_by(brain_id=b.id, kind="entity").count()
        assert entity_pages == 2                                                 # pages upserted


# =============================================================================================
# (9) Embedding-freeze equivalence (Part A)
# =============================================================================================
class TestEmbeddingFreezeEquivalence:
    def test_frozen_vector_equals_reembed_and_is_not_recomputed(self, db_session):
        # Part A byte-identity: the Node.embedding written by REUSING a frozen review-mode vector
        # equals the embedding the AUTO path computes by re-embedding the same "name + summary"
        # text (deterministic FakeLLM). And the frozen path does NOT re-embed the entity text.
        text = "Globex ticketing"
        expected = FakeLLM(responses=[]).embed(text)

        # Review path: reconcile freezes the vector; commit reuses it (spy proves no re-embed).
        b1 = create_brain(db_session, name="B1"); db_session.flush()
        plan_review = reconcile(
            db_session, b1.id,
            ExtractionResult(entities=[ExtractedEntity(name="Globex", type="org",
                                                       summary="ticketing")]),
            FakeLLM(responses=[]), settings=_settings(), compute_candidates=True)
        assert plan_review.nodes[0].embedding == expected   # frozen == embed(text)
        src1 = _review_source(db_session, b1.id)
        spy = _EmbedSpyLLM(expected)
        _commit(db_session, _settings(), spy, b1.id, src1, [], plan_review, page_drafts=[])
        frozen_node = db_session.query(Node).filter_by(brain_id=b1.id, name="Globex").one()
        assert text not in spy.embed_texts                  # entity text was NOT re-embedded

        # Auto path: no frozen vector → commit re-embeds "name + summary" at write time.
        b2 = create_brain(db_session, name="B2"); db_session.flush()
        plan_auto = reconcile(
            db_session, b2.id,
            ExtractionResult(entities=[ExtractedEntity(name="Globex", type="org",
                                                       summary="ticketing")]),
            FakeLLM(responses=[]), settings=_settings(), compute_candidates=False)
        assert plan_auto.nodes[0].embedding is None
        src2 = _review_source(db_session, b2.id)
        _commit(db_session, _settings(), FakeLLM(responses=[]), b2.id, src2, [], plan_auto,
                page_drafts=[])
        auto_node = db_session.query(Node).filter_by(brain_id=b2.id, name="Globex").one()

        # The two independently-produced vectors are byte-identical.
        assert list(frozen_node.embedding) == list(auto_node.embedding) == expected
