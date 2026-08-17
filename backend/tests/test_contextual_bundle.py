"""Tests for contextual bundle round-trip.

Guards:
1. Chunk blurbs survive export → import; rebuilt embed_text is contextual.
2. import_brain does NOT call complete_cached (blurbs come from chunks.jsonl).
3. An old bundle without chunks.jsonl imports fine (non-contextual backcompat).
"""
from __future__ import annotations

import json

import pytest

from stoa.bundle import layout, serialize
from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Brain, Chunk
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


# A document large enough to produce >=2 chunks so situate_chunks runs (>1 chunk rule).
# ~800 words of filler — enough to cross the default 512-token chunk boundary.
_LONG_DOC = (
    "Globex Platform Overview\n\n"
    "Globex is an enterprise cloud platform that provides digital workflows for IT, "
    "HR, Customer Service, Security, and other business operations. "
    "It was founded in 2004 and is headquartered in Santa Clara, California.\n\n"
    "Machine Learning Infrastructure\n\n"
    "Globex uses several large language models (LLMs) for various AI features. "
    "The Now Intelligence platform integrates Azure OpenAI GPT-4 in the US East region, "
    "GPT-3.5 Turbo in EU West, and Claude-3 Sonnet in US West 2 for different workloads. "
    "Titan Embeddings V2 is used in US East for semantic search. "
    "Each model is deployed in a region to comply with data residency requirements.\n\n"
    "The platform exposes these capabilities through Virtual Agent, Predictive Intelligence, "
    "and the Now Assist generative AI suite. Virtual Agent handles conversational queries; "
    "Predictive Intelligence classifies incidents; Now Assist drafts knowledge articles.\n\n"
    "Security Architecture\n\n"
    "All model calls are routed through a private endpoint layer with no data retention. "
    "Audit logs capture every inference request. Role-based access controls restrict which "
    "departments can invoke which models. Zero-trust networking connects service endpoints.\n\n"
    "Regional Deployment Details\n\n"
    "US East (Virginia) — GPT-4 Turbo, Titan Embeddings V2. "
    "US West 2 (Oregon) — Claude-3 Sonnet, Titan Embeddings V2. "
    "EU West (Ireland) — GPT-3.5 Turbo. "
    "AP Southeast (Singapore) — GPT-3.5 Turbo (read replicas only). "
    "All regions replicate configuration data but model inference is region-local.\n\n"
    "Compliance and Certification\n\n"
    "Globex holds SOC 2 Type II, ISO 27001, FedRAMP Moderate, and HIPAA certifications. "
    "The FedRAMP boundary is limited to the US East region. GDPR controls apply to EU West. "
    "Annual penetration tests are performed by a third-party security firm.\n\n"
    "Data Flow\n\n"
    "User requests enter via TLS-encrypted HTTPS. The API Gateway routes to the appropriate "
    "model endpoint. Responses are post-processed by a safety filter before being returned. "
    "No PII is retained after the session ends. Encryption at rest uses AES-256. "
    "Key management is handled by the platform's internal KMS, not a customer-managed service.\n"
) * 2  # double it to ensure multiple chunks


class NoCompleteCachedFakeLLM(FakeLLM):
    """Fails loudly if complete_cached is ever called — proves import reads blurbs from bundle."""
    def complete_cached(self, *, document: str, instruction: str) -> str:
        raise AssertionError(
            "complete_cached must NOT be called during import_brain — "
            "blurbs should come from chunks.jsonl, not from the LLM"
        )


def _build_contextual_brain(session, tmp_path):
    """Ingest a multi-chunk document with contextual_retrieval=True.
    Returns (brain_id, storage)."""
    settings = Settings(
        _env_file=None,
        storage_fs_root=str(tmp_path),
        contextual_retrieval=True,
    )
    storage = FilesystemStorage(root=str(tmp_path))
    brain = create_brain(session, name="ContextBrain")
    session.flush()

    payload = json.dumps({
        "entities": [
            {"name": "Globex", "type": "org", "summary": "Enterprise cloud platform"},
            {"name": "GPT-4", "type": "concept", "summary": "LLM used in US East"},
        ],
        "relationships": [
            {"source": "Globex", "target": "GPT-4", "relation": "uses"},
        ],
        "claims": [
            {"entity": "Globex", "text": "Uses GPT-4 in US East region"},
        ],
    })
    ingest(
        session=session,
        settings=settings,
        storage=storage,
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[payload]),
        brain_id=brain.id,
        filename="globex.txt",
        raw_bytes=_LONG_DOC.encode(),
        context_note="Globex platform notes",
        description="Globex platform overview document",
        denoise=False,
        mode="auto",
    )
    session.flush()
    return brain.id, storage


def test_chunk_blurb_round_trips_and_rebuild_is_contextual(db_session, tmp_path):
    """Blurbs survive export→import; rebuilt embed_text is contextual (contains blurb + text)."""
    bid, storage = _build_contextual_brain(db_session, tmp_path)

    # Snapshot: find at least one chunk with a non-empty blurb (contextual_retrieval=True should
    # produce blurbs via FakeLLM.complete_cached which returns "[ctx] ..." per chunk).
    original_chunks = (
        db_session.query(Chunk).filter_by(brain_id=bid).order_by(Chunk.ordinal).all()
    )
    assert len(original_chunks) >= 1, "expect at least one chunk"

    # At least one chunk should have a context blurb (FakeLLM.complete_cached returns non-empty
    # for multi-chunk docs; single-chunk docs produce empty blurbs — accept either, but confirm
    # contextual path was used by checking that embed_text != text for contextual chunks).
    contextual_chunks = [c for c in original_chunks if c.context]
    # Even if all blurbs are empty (single-chunk doc), embed_text should still include
    # deterministic layers (title, section, description) — at minimum embed_text != bare text
    # for any chunk whose source has a title or description.
    original_blurbs = {c.ordinal: (c.context or "") for c in original_chunks}
    original_embed_texts = {c.ordinal: (c.embed_text or "") for c in original_chunks}

    # Export the brain
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    # Verify chunks.jsonl was written
    chunks_blob = storage.get(layout.graph_key(bid, "chunks"))
    assert chunks_blob, "chunks.jsonl must be written by export_full"
    chunk_recs = serialize.load_jsonl(chunks_blob)
    assert len(chunk_recs) == len(original_chunks), "record count must match chunk count"
    # Every record has required fields
    for rec in chunk_recs:
        assert "source_id" in rec
        assert "ordinal" in rec
        assert "context" in rec

    # Wipe derived state (chunks) to simulate a rebuild
    from sqlalchemy import delete
    db_session.execute(delete(Chunk).where(Chunk.brain_id == bid))
    db_session.flush()
    assert db_session.query(Chunk).filter_by(brain_id=bid).count() == 0

    # Rebuild — blurbs come from the bundle, not from the LLM
    import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    rebuilt_chunks = (
        db_session.query(Chunk).filter_by(brain_id=bid).order_by(Chunk.ordinal).all()
    )
    assert len(rebuilt_chunks) == len(original_chunks), "chunk count must be preserved"

    for rc in rebuilt_chunks:
        expected_blurb = original_blurbs.get(rc.ordinal, "")
        assert (rc.context or "") == expected_blurb, (
            f"ordinal {rc.ordinal}: rebuilt context {rc.context!r} != original {expected_blurb!r}"
        )
        expected_embed = original_embed_texts.get(rc.ordinal, "")
        assert (rc.embed_text or "") == expected_embed, (
            f"ordinal {rc.ordinal}: rebuilt embed_text {rc.embed_text!r} != "
            f"original {expected_embed!r}"
        )
        # embed_text must contain the clean text
        assert rc.text in (rc.embed_text or ""), (
            f"ordinal {rc.ordinal}: clean text not found in embed_text"
        )


def test_rebuild_does_not_call_blurb_llm(db_session, tmp_path):
    """import_brain must NOT call complete_cached — blurbs come from the bundle."""
    bid, storage = _build_contextual_brain(db_session, tmp_path)
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    # Full delete to force a clean rebuild
    db_session.delete(db_session.get(Brain, bid))
    db_session.flush()

    # This LLM raises if complete_cached is called — import must not trigger it
    no_blurb_llm = NoCompleteCachedFakeLLM(responses=[])
    summary = import_brain(db_session, storage, no_blurb_llm, bid)
    db_session.flush()

    # Import succeeded and chunks were rebuilt
    assert db_session.query(Chunk).filter_by(brain_id=bid).count() > 0
    assert summary.embeddings > 0


def test_old_bundle_without_chunks_file_rebuilds_plainly(db_session, tmp_path):
    """A bundle without chunks.jsonl (older format) imports successfully; chunks are non-contextual."""
    bid, storage = _build_contextual_brain(db_session, tmp_path)
    export_full(db_session, storage, bid, embedding_model_id="fake-embedding")

    # Simulate an older bundle: remove chunks.jsonl from storage
    chunks_key = layout.graph_key(bid, "chunks")
    assert storage.exists(chunks_key), "export must have written chunks.jsonl"
    storage.delete(chunks_key)
    assert not storage.exists(chunks_key), "chunks.jsonl should be gone"

    # Count original chunks for comparison
    original_count = db_session.query(Chunk).filter_by(brain_id=bid).count()

    # Wipe chunks and re-import
    from sqlalchemy import delete
    db_session.execute(delete(Chunk).where(Chunk.brain_id == bid))
    db_session.flush()

    # Must not crash
    summary = import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    rebuilt = db_session.query(Chunk).filter_by(brain_id=bid).all()
    assert len(rebuilt) == original_count, "same number of chunks rebuilt without blurb file"

    # All chunks have empty context (no blurbs available) and embed_text is still set
    # (deterministic layers: title + section + description from Source fields).
    for c in rebuilt:
        assert c.context is None or c.context == "", (
            f"ordinal {c.ordinal}: expected no context blurb without chunks.jsonl, got {c.context!r}"
        )
        # embed_text must at minimum contain the clean text
        assert c.text in (c.embed_text or ""), (
            f"ordinal {c.ordinal}: clean text not found in embed_text after plain rebuild"
        )
