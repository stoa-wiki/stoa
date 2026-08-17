"""The claim source-span columns travel in the portable bundle. source_quote /
quote_start / quote_end / source_verified round-trip verbatim; chunk_id is BRAIN-SCOPED on import like
the other FKs — the chunks are a re-derived cache with fresh ids, so the imported claim's chunk_id
lands NULL rather than dangling at a foreign/stale chunk (the offsets stay valid against the
deterministically re-derived chunk text)."""
import json

from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Brain, Claim
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


def _extraction(entity, text, quote):
    return json.dumps({"entities": [{"name": entity, "type": "person", "summary": ""}],
                       "relationships": [],
                       "claims": [{"entity": entity, "text": text, "quote": quote}]})


def _ingest(session, bid, tmp, response, raw):
    settings = Settings(_env_file=None, storage_fs_root=str(tmp))
    ingest(session=session, settings=settings, storage=FilesystemStorage(root=str(tmp)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=[response]), brain_id=bid,
           filename="s.txt", raw_bytes=raw.encode(), context_note="n", description="d",
           denoise=False, mode="auto")
    session.flush()


def test_span_columns_roundtrip_and_chunk_id_is_brain_scoped(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    quote = "Alice joined Acme in 2020"
    _ingest(db_session, b.id, tmp_path,
            _extraction("Alice", "Alice joined Acme in 2020", quote),
            "Alice joined Acme in 2020. She works at Acme.")

    before = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert before.source_verified is True and before.chunk_id is not None
    q_start, q_end, q_text = before.quote_start, before.quote_end, before.source_quote

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    after = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert after.source_quote == q_text
    assert after.quote_start == q_start and after.quote_end == q_end
    assert after.source_verified is True
    # chunk_id is brain-scoped: the referenced chunk row (old id) isn't in the imported brain
    # (chunks re-derived with fresh ids) → NULL, never a dangling cross-brain FK.
    assert after.chunk_id is None


def test_unverified_flag_roundtrips(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    fabricated = "Alice secretly founded Globex in 1999"
    _ingest(db_session, b.id, tmp_path,
            _extraction("Alice", "Alice founded Globex", fabricated),
            "Alice joined Acme in 2020.")

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    after = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert after.source_verified is False          # the faithfulness flag travels with the bundle
    assert after.source_quote == fabricated
    assert after.chunk_id is None
