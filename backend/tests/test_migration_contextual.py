from sqlalchemy import text

from stoa.models import Source, Chunk
from stoa.repository import create_brain


def test_chunk_has_embed_text_and_context_columns(db_session):
    cols = {row[0] for row in db_session.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name='chunks'"))}
    assert {"embed_text", "context"} <= cols


def test_textsearch_indexes_embed_text_via_coalesce(db_session):
    b = create_brain(db_session, name="W"); db_session.flush()
    src = Source(brain_id=b.id, title="t.md", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    # a term present ONLY in embed_text (the contextual prefix), not in the clean text
    db_session.add(Chunk(brain_id=b.id, source_id=src.id, text="bare body", ordinal=0,
                         embed_text="ZEPHYRUNIQUE prefix context\n\nbare body"))
    db_session.flush()
    hit = db_session.execute(text(
        "SELECT count(*) FROM chunks WHERE textsearch @@ to_tsquery('english', 'zephyrunique')"
    )).scalar()
    assert hit == 1


def test_textsearch_falls_back_to_text_when_embed_text_null(db_session):
    b = create_brain(db_session, name="W2"); db_session.flush()
    src = Source(brain_id=b.id, title="t.md", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    db_session.add(Chunk(brain_id=b.id, source_id=src.id, text="plainword body", ordinal=0))  # embed_text NULL
    db_session.flush()
    hit = db_session.execute(text(
        "SELECT count(*) FROM chunks WHERE textsearch @@ to_tsquery('english', 'plainword')"
    )).scalar()
    assert hit == 1
