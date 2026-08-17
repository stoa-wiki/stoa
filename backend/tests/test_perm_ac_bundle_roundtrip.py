"""Combined bundle round-trip (one brain carries BOTH features' columns).

`test_bundle_span_portability` (source_quote/quote_start/quote_end/source_verified) and
`test_bundle_valid_time_portability` (valid_from/valid_to/valid_precision) each round-trip THEIR OWN
columns. The gap this closes: a SINGLE claim carrying BOTH the span AND the valid-time columns must
survive export→import together (no codec cross-talk), and the span's `chunk_id` stays BRAIN-SCOPED on import
(re-derived chunks get fresh ids → the imported claim's chunk_id lands NULL, never a dangling/foreign FK).

Fast unit over the filesystem storage seam (the existing s3 seam suffices — not re-tested).
"""
from datetime import datetime, timezone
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


def _utc(y):
    return datetime(y, 1, 1, tzinfo=timezone.utc)


def _extraction_a_and_c(entity, text, quote, *, vf, vt, prec):
    # ONE claim carrying BOTH A's verbatim quote AND C's explicit valid-time.
    return json.dumps({
        "entities": [{"name": entity, "type": "org", "summary": ""}],
        "relationships": [],
        "claims": [{"entity": entity, "text": text, "quote": quote,
                    "valid_from": vf, "valid_to": vt, "valid_precision": prec}],
    })


def _ingest(session, bid, tmp, response, raw):
    settings = Settings(_env_file=None, storage_fs_root=str(tmp))
    ingest(session=session, settings=settings, storage=FilesystemStorage(root=str(tmp)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=[response]), brain_id=bid,
           filename="s.txt", raw_bytes=raw.encode(), context_note="n", description="d",
           denoise=False, mode="auto")
    session.flush()


def test_span_and_valid_time_roundtrip_together_and_chunk_id_brain_scoped(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    quote = "Bob was CEO of Acme from 2018 to 2022"
    raw = "Bob was CEO of Acme from 2018 to 2022. He then retired."
    _ingest(db_session, b.id, tmp_path,
            _extraction_a_and_c("Acme", "Bob was CEO", quote, vf="2018", vt="2022", prec="year"),
            raw)

    before = db_session.query(Claim).filter_by(brain_id=b.id).one()
    # A: the span located + verified; C: the dates parsed — BOTH present on the SAME claim pre-export.
    assert before.source_verified is True and before.chunk_id is not None
    assert before.source_quote == quote
    q_start, q_end = before.quote_start, before.quote_end
    assert before.valid_from == _utc(2018) and before.valid_to == _utc(2022)
    assert before.valid_precision == "year"

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    after = db_session.query(Claim).filter_by(brain_id=b.id).one()
    # A columns survive verbatim...
    assert after.source_quote == quote
    assert after.quote_start == q_start and after.quote_end == q_end
    assert after.source_verified is True
    # ...C columns survive verbatim, on the SAME claim (no codec cross-talk)...
    assert after.valid_from == _utc(2018) and after.valid_to == _utc(2022)
    assert after.valid_precision == "year"
    # ...and A's chunk_id is brain-scoped: re-derived chunks get fresh ids → NULL, never a foreign FK.
    assert after.chunk_id is None


def test_combined_unverified_span_with_dates_roundtrips(db_session, tmp_path):
    # An UNVERIFIED span (quote absent from the source) that ALSO carries valid-time: both the false
    # faithfulness flag AND the dates must travel together intact.
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    fabricated = "Acme was founded on the moon in 1850"
    _ingest(db_session, b.id, tmp_path,
            _extraction_a_and_c("Acme", "Acme was founded", fabricated,
                                vf="1850", vt=None, prec="year"),
            "Acme was founded in 1850 in Ohio.")

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    after = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert after.source_verified is False        # A: unlocatable quote flag travels
    assert after.source_quote == fabricated
    assert after.valid_from == _utc(1850) and after.valid_to is None   # C: dates travel
    assert after.chunk_id is None
