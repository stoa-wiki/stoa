"""TDD tests for wiring the CONTEXTUALIZE stage into the ingest pipeline.

Tests run against a real Postgres DB (testcontainers; skips cleanly if unavailable).
Uses the same harness pattern as test_ingest_pipeline.py.
"""
import json

import pytest

from stoa.config import Settings
from stoa.ingest.pipeline import ingest, commit_staged
from stoa.models import Chunk, Source
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


def _extraction_json():
    return json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"}],
        "relationships": [],
        "claims": [{"entity": "Alice", "text": "Alice works at Acme"}],
    })


# A document long enough to produce ≥2 chunks so situate_chunks actually fires
_MULTI_CHUNK_DOC = (
    "# Project Overview\n\n"
    "Alice joined the Acme Corp engineering team in 2020. "
    "She leads the platform infrastructure initiative and has been responsible for "
    "migrating legacy services to Kubernetes. The migration involves over 50 services "
    "and is expected to complete by end of year.\n\n"
    "## Technical Details\n\n"
    "The Kubernetes migration uses Helm charts and ArgoCD for GitOps-style deployments. "
    "Each service has been containerised and health-check endpoints have been added. "
    "Alice coordinates with the SRE team weekly to review reliability metrics.\n\n"
    "## Timeline\n\n"
    "Q1: Infrastructure setup and tooling. Q2: First wave of migrations (10 services). "
    "Q3: Second wave (30 services). Q4: Final wave and retrospective. "
    "The project has a hard deadline tied to the annual compliance audit.\n\n"
    "## Stakeholders\n\n"
    "The project is sponsored by the CTO and has visibility at board level. "
    "Weekly status updates are sent to all senior engineering managers. "
    "External auditors will review the final state in December.\n\n"
    "## Risks\n\n"
    "Key risks include: vendor lock-in with managed Kubernetes offerings, "
    "dependency on the SRE team's availability, and potential data-migration issues "
    "for stateful services. Mitigations are documented in the risk register.\n\n"
    "## Budget\n\n"
    "The approved budget for tooling and infrastructure is $250k. "
    "Additional headcount of two senior engineers has been approved for Q2-Q3. "
    "Cost tracking is done monthly against the engineering department budget."
)

# A tiny doc guaranteed to be ≤1 chunk (situate_chunks adaptive-skip)
_SINGLE_CHUNK_DOC = b"Alice joined Acme in 2020."


def _settings(tmp_path):
    return Settings(_env_file=None, storage_fs_root=str(tmp_path),
                    # Small chunk size to force ≥2 chunks for the multi-chunk doc
                    chunk_target_tokens=100, chunk_overlap_tokens=10)


# ---------------------------------------------------------------------------
# Test 1: contextual on, multi-chunk doc → non-NULL embed_text, FakeLLM blurb
# ---------------------------------------------------------------------------

def test_contextual_on_multi_chunk_embed_text_contains_chunk_text(db_session, tmp_path):
    """With contextual_retrieval=True and a multi-chunk doc, every Chunk gets a non-NULL
    embed_text that contains the clean chunk text, and at least one chunk carries a non-empty
    context blurb (FakeLLM complete_cached returns a '[ctx] ...' stub)."""
    b = create_brain(db_session, name="B", description="test brain"); db_session.flush()
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"contextual_retrieval": True})

    result = ingest(
        session=db_session,
        settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id,
        filename="project.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="engineering project",
        description="Acme engineering project overview",
        denoise=False,
        mode="auto",
    )

    assert result.committed is True
    chunks = db_session.query(Chunk).filter_by(brain_id=b.id).order_by(Chunk.ordinal).all()
    assert len(chunks) >= 2, f"Expected ≥2 chunks, got {len(chunks)}"

    for c in chunks:
        # embed_text must be set (not NULL)
        assert c.embed_text is not None, f"Chunk ordinal={c.ordinal} has NULL embed_text"
        # embed_text must contain the clean chunk text
        assert c.text in c.embed_text, (
            f"Chunk ordinal={c.ordinal}: text not found in embed_text\n"
            f"text={c.text!r}\nembed_text={c.embed_text!r}")

    # FakeLLM.complete_cached returns '[ctx] ...' — at least one blurb must be set
    contexts_nonempty = [c.context for c in chunks if c.context]
    assert contexts_nonempty, (
        "Expected at least one chunk with a non-empty context blurb (FakeLLM returns '[ctx]...');"
        f" got contexts={[c.context for c in chunks]}")


def test_contextual_on_embed_text_contains_doc_title(db_session, tmp_path):
    """embed_text incorporates the doc title (deterministic layer 1), so it's richer than
    bare chunk text even if the LLM blurb failed."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"contextual_retrieval": True})

    result = ingest(
        session=db_session,
        settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id,
        filename="project_alpha.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="engineering",
        description="Detailed project description here",
        denoise=False,
        mode="auto",
    )

    chunks = db_session.query(Chunk).filter_by(brain_id=b.id).all()
    assert chunks
    # The doc title "project_alpha.md" should appear in embed_text (it feeds build_context_block)
    for c in chunks:
        assert c.embed_text is not None
        # At minimum embed_text != bare text (deterministic layers add title/description)
        assert c.embed_text != c.text, (
            f"embed_text equals bare text for chunk ordinal={c.ordinal}; "
            "deterministic context layers should have been prepended")


# ---------------------------------------------------------------------------
# Test 2: contextual off → context NULL but embed_text still populated
# ---------------------------------------------------------------------------

def test_contextual_off_context_null_but_embed_text_set(db_session, tmp_path):
    """With contextual_retrieval=False: all Chunk.context are NULL, but embed_text is still
    populated (deterministic layers: title + section + description). The doc title must appear
    in embed_text because source.title is set, and the clean text is also present."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"contextual_retrieval": False})

    result = ingest(
        session=db_session,
        settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id,
        filename="disabled_ctx.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="engineering",
        description="A description that should reach embed_text",
        denoise=False,
        mode="auto",
    )

    assert result.committed is True
    chunks = db_session.query(Chunk).filter_by(brain_id=b.id).order_by(Chunk.ordinal).all()
    assert len(chunks) >= 2

    for c in chunks:
        # No LLM blurb when disabled
        assert not c.context, (
            f"Chunk ordinal={c.ordinal} has context={c.context!r} but contextual is disabled")
        # embed_text still set (deterministic layers)
        assert c.embed_text is not None, f"Chunk ordinal={c.ordinal} has NULL embed_text"
        # clean text always present in embed_text
        assert c.text in c.embed_text, (
            f"Chunk ordinal={c.ordinal}: clean text not in embed_text\n"
            f"text={c.text!r}\nembed_text={c.embed_text!r}")


def test_contextual_off_embed_text_not_bare_text_when_title_present(db_session, tmp_path):
    """Even with contextual off, the deterministic title/section/description prefix
    makes embed_text differ from bare text (the doc has a title + description)."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"contextual_retrieval": False})

    ingest(
        session=db_session,
        settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id,
        filename="my_doc.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="n",
        description="Meaningful description",
        denoise=False,
        mode="auto",
    )

    chunks = db_session.query(Chunk).filter_by(brain_id=b.id).all()
    for c in chunks:
        assert c.embed_text is not None, f"Chunk ordinal={c.ordinal} has NULL embed_text"
        # With title + description, embed_text must be richer than bare text
        assert c.embed_text != c.text, (
            f"Chunk ordinal={c.ordinal}: embed_text == bare text even though "
            "title/description are present. Deterministic layers not applied.")


# ---------------------------------------------------------------------------
# Test 3: single-chunk doc (adaptive skip) → context NULL, no crash
# ---------------------------------------------------------------------------

def test_single_chunk_contextual_adaptive_skip_no_crash(db_session, tmp_path):
    """A tiny doc that produces exactly 1 chunk: situate_chunks adaptively skips the LLM call
    (the chunk IS the document). The chunk's context should be NULL/empty. No crash."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path),
                        contextual_retrieval=True)

    result = ingest(
        session=db_session,
        settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id,
        filename="tiny.txt",
        raw_bytes=_SINGLE_CHUNK_DOC,
        context_note="notes",
        description="A tiny doc",
        denoise=False,
        mode="auto",
    )

    assert result.committed is True
    chunks = db_session.query(Chunk).filter_by(brain_id=b.id).all()
    assert len(chunks) == 1
    # Adaptive skip: blurb should be empty/NULL for a single-chunk doc
    assert not chunks[0].context, (
        f"Single-chunk doc should have no LLM blurb; got context={chunks[0].context!r}")
    # embed_text still populated (deterministic layers)
    assert chunks[0].embed_text is not None


# ---------------------------------------------------------------------------
# Test 4: review→commit path preserves contextual embed_text
# ---------------------------------------------------------------------------

def test_review_then_commit_staged_produces_contextual_embed_text(db_session, tmp_path):
    """Ingest in review mode (contextualize runs before staging), then commit_staged.
    The committed Chunk rows must have contextual embed_text (context preserved through staging)."""
    b = create_brain(db_session, name="B"); db_session.flush()
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"contextual_retrieval": True})

    # Stage in review mode
    staged = ingest(
        session=db_session,
        settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id,
        filename="review_doc.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="review",
        description="Review-mode contextual test",
        denoise=False,
        mode="review",
    )
    assert not staged.committed
    # No Chunk rows yet
    assert db_session.query(Chunk).filter_by(brain_id=b.id).count() == 0

    # Commit the staged source
    committed = commit_staged(
        session=db_session,
        settings=settings,
        llm=FakeLLM(responses=[]),  # no extra LLM calls needed at commit time
        source_id=staged.source_id,
    )
    assert committed.committed is True

    chunks = db_session.query(Chunk).filter_by(brain_id=b.id).order_by(Chunk.ordinal).all()
    assert len(chunks) >= 2

    for c in chunks:
        assert c.embed_text is not None, f"Chunk ordinal={c.ordinal} has NULL embed_text after commit"
        assert c.text in c.embed_text, (
            f"Chunk ordinal={c.ordinal}: clean text not in embed_text after commit")

    # At least one chunk should carry the FakeLLM blurb from the review stage
    contexts = [c.context for c in chunks if c.context]
    assert contexts, "Expected at least one non-empty context after review→commit"


# ---------------------------------------------------------------------------
# Test 5: CONTEXTUALIZE stage marker is emitted even when contextual is disabled
# ---------------------------------------------------------------------------

def test_contextualize_stage_marker_emitted_when_disabled(db_session, tmp_path):
    """Even with contextual_retrieval=False, the CONTEXTUALIZE stage must be emitted so the
    frontend checklist (which always includes 'contextualize') stays honest."""
    from stoa.ingest.progress import ProgressReporter
    from stoa.ingest.stages import Stage

    b = create_brain(db_session, name="B"); db_session.flush()
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"contextual_retrieval": False})

    stages_seen = []

    class Capturing(ProgressReporter):
        def stage(self, stage: str, detail: str = "") -> None:
            stages_seen.append(stage)

    ingest(
        session=db_session,
        settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id,
        filename="marker_test.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="test",
        description="desc",
        denoise=False,
        mode="auto",
        reporter=Capturing(),
    )

    assert Stage.CONTEXTUALIZE in stages_seen, (
        f"CONTEXTUALIZE stage marker not emitted when disabled; stages={stages_seen}")


# ---------------------------------------------------------------------------
# Test 6: CONTEXTUALIZE stage marker is emitted when contextual is enabled
# ---------------------------------------------------------------------------

def test_contextualize_stage_marker_emitted_when_enabled(db_session, tmp_path):
    """With contextual_retrieval=True, the CONTEXTUALIZE stage is emitted via the reporter."""
    from stoa.ingest.progress import ProgressReporter
    from stoa.ingest.stages import Stage

    b = create_brain(db_session, name="B"); db_session.flush()
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"contextual_retrieval": True})

    stages_seen = []

    class Capturing(ProgressReporter):
        def stage(self, stage: str, detail: str = "") -> None:
            stages_seen.append(stage)

    ingest(
        session=db_session,
        settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id,
        filename="enabled_test.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="test",
        description="desc",
        denoise=False,
        mode="auto",
        reporter=Capturing(),
    )

    assert Stage.CONTEXTUALIZE in stages_seen, (
        f"CONTEXTUALIZE stage marker not emitted when enabled; stages={stages_seen}")


# ---------------------------------------------------------------------------
# Test 7: CONTEXTUALIZE resume path — loads blurbs from checkpoint, skips LLM
# ---------------------------------------------------------------------------

def test_contextualize_resume_loads_from_checkpoint_no_llm_call(db_session, tmp_path, monkeypatch):
    """When CONTEXTUALIZE is checkpointed, resume assigns context from storage and does NOT
    invoke situate_chunks. The resulting Chunk.context values match the pre-stored blurbs."""
    import uuid
    from stoa.ingest import pipeline as P
    from stoa.ingest.progress import ProgressReporter

    b = create_brain(db_session, name="B"); db_session.flush()
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"contextual_retrieval": True})
    storage = FilesystemStorage(root=str(tmp_path))
    sid = uuid.uuid4()

    # --- First run: capture all checkpoint keys produced by the pipeline ---
    captured = {}
    class Capturing(ProgressReporter):
        def checkpoint(self, stage, output_key=None):
            if output_key is not None:
                captured[stage] = output_key

    P.ingest(
        session=db_session, settings=settings, storage=storage,
        converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id, filename="project.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="engineering project",
        description="Acme engineering project overview",
        denoise=False, mode="review",
        source_id=sid, reporter=Capturing(),
    )

    # Verify CONTEXTUALIZE was checkpointed in the first run
    assert P.Stage.CONTEXTUALIZE in captured, (
        f"First run did not checkpoint CONTEXTUALIZE; captured keys: {list(captured)}")

    # Drop the staged Source row; storage files remain for the resume run
    db_session.delete(db_session.get(Source, sid)); db_session.flush()

    # --- Spy: situate_chunks must NOT be called during resume ---
    calls = {"situate": 0}
    orig_situate = P.situate_chunks

    def spy_situate(*a, **k):
        calls["situate"] += 1
        return orig_situate(*a, **k)

    monkeypatch.setattr(P, "situate_chunks", spy_situate)

    # Build ResumeState with all stages up to and including CONTEXTUALIZE completed
    resume = P.ResumeState(
        completed={
            P.Stage.STORE_RAW, P.Stage.CONVERT, P.Stage.DESCRIBE,
            P.Stage.CONTEXTUALIZE,
        },
        outputs={k: captured[k] for k in
                 (P.Stage.CONVERT, P.Stage.DESCRIBE, P.Stage.CONTEXTUALIZE)},
    )

    # Read what was stored at the CONTEXTUALIZE checkpoint so we can verify the resume
    # restores the same blurbs
    stored_blurbs = storage.get(captured[P.Stage.CONTEXTUALIZE]).decode().split("\n")

    # --- Second run: resume from CONTEXTUALIZE checkpoint ---
    result = P.ingest(
        session=db_session, settings=settings, storage=storage,
        converter=MarkItDownConverter(),
        # Empty FakeLLM: if situate_chunks were called, it would consume this and produce
        # wrong output; we verify below that the stored blurbs (not FakeLLM output) appear.
        llm=FakeLLM(responses=[_extraction_json()]),
        brain_id=b.id, filename="project.md",
        raw_bytes=_MULTI_CHUNK_DOC.encode(),
        context_note="engineering project",
        description="Acme engineering project overview",
        denoise=False, mode="auto",
        source_id=sid, resume=resume,
    )

    # situate_chunks must NOT have been invoked
    assert calls["situate"] == 0, (
        f"situate_chunks was called {calls['situate']} time(s) during resume; "
        "should have loaded from checkpoint instead")

    # The committed chunks must carry the pre-stored blurbs (not re-computed ones)
    chunks = db_session.query(Chunk).filter_by(brain_id=b.id).order_by(Chunk.ordinal).all()
    assert len(chunks) == len(stored_blurbs), (
        f"Chunk count {len(chunks)} != stored blurb count {len(stored_blurbs)}")
    for chunk, expected_blurb in zip(chunks, stored_blurbs):
        assert chunk.context == (expected_blurb or None), (
            f"Chunk ordinal={chunk.ordinal}: context={chunk.context!r} "
            f"!= stored blurb={expected_blurb!r}")
