"""The verbatim source-span + deterministic faithfulness gate, end-to-end through
commit. Every committed claim binds to the chunk it was extracted from; a quote that can be located
(exact or fuzzy) is verified with its span stamped; a quote that CANNOT be located is flagged
(source_verified=False) and committed anyway — never silently dropped, never silently trusted."""
import json

from stoa.config import Settings
from stoa.ingest.pipeline import ingest, commit_staged
from stoa.models import Chunk, Claim
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


def _extraction(entity: str, text: str, quote: str) -> str:
    return json.dumps({
        "entities": [{"name": entity, "type": "person", "summary": ""}],
        "relationships": [],
        "claims": [{"entity": entity, "text": text, "quote": quote}],
    })


def _ingest(session, bid, tmp, responses, raw, *, mode="auto", description="d"):
    settings = Settings(_env_file=None, storage_fs_root=str(tmp))
    return ingest(session=session, settings=settings, storage=FilesystemStorage(root=str(tmp)),
                  converter=MarkItDownConverter(), llm=FakeLLM(responses=responses), brain_id=bid,
                  filename="s.txt", raw_bytes=raw.encode(), context_note="n", description=description,
                  denoise=False, mode=mode)


def test_span_stamped_at_commit_exact(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    quote = "Alice joined Acme in 2020"
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Alice", "Alice joined Acme in 2020", quote)],
            "Alice joined Acme in 2020. She works at Acme.")
    claim = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert claim.source_verified is True
    assert claim.source_quote == quote
    assert claim.chunk_id is not None
    chunk = db_session.get(Chunk, claim.chunk_id)
    # the stored offsets slice the chunk text back to the exact quote
    assert chunk.text[claim.quote_start:claim.quote_end] == quote


def test_fuzzy_locate_stores_span_verified(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    # The emitted quote differs from the source by case + whitespace only → not an exact substring,
    # so the fuzzy path locates the CONTAINING SENTENCE and still verifies.
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Dana", "Dana became CEO", "dana   was appointed ceo in 2021")],
            "The board met. Dana was appointed CEO in 2021. The end.")
    claim = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert claim.source_verified is True
    assert claim.chunk_id is not None
    chunk = db_session.get(Chunk, claim.chunk_id)
    assert chunk.text[claim.quote_start:claim.quote_end] == "Dana was appointed CEO in 2021."


def test_fabricated_quote_is_flagged_not_dropped_not_trusted(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    fabricated = "Alice secretly founded Globex in 1999"
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Alice", "Alice founded Globex", fabricated)],
            "Alice joined Acme in 2020. She works at Acme.")
    claim = db_session.query(Claim).filter_by(brain_id=b.id).one()   # NOT dropped — still committed
    assert claim.source_verified is False                           # NOT silently trusted — flagged
    assert claim.chunk_id is None
    assert claim.quote_start is None and claim.quote_end is None
    assert claim.source_quote == fabricated                        # the unlocatable quote is retained


def test_review_mode_commit_stamps_the_flag(db_session, tmp_path):
    """The review→approve path (commit_staged) runs the same faithfulness gate: a flagged claim
    commits WITH the flag (surfaced in the existing review/graph surfaces, not silently trusted)."""
    b = create_brain(db_session, name="B"); db_session.flush()
    fabricated = "Bob dissolved the company"
    res = _ingest(db_session, b.id, tmp_path,
                  [_extraction("Bob", "Bob dissolved the company", fabricated)],
                  "Bob joined the company in 2018.", mode="review")
    assert res.committed is False
    commit_staged(session=db_session, settings=Settings(_env_file=None, storage_fs_root=str(tmp_path)),
                  llm=FakeLLM(responses=[]), source_id=res.source_id)
    db_session.flush()
    claim = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert claim.source_verified is False and claim.source_quote == fabricated
