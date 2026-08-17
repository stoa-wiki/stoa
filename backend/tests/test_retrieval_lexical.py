from sqlalchemy import select, func

from stoa.models import Chunk, Source
from stoa.repository import create_brain


def test_chunk_textsearch_column_is_db_generated(db_session):
    """The tsvector column is populated by Postgres from `text` — the ORM never writes it.
    Inserting a Chunk with NO textsearch value must still yield a populated, queryable tsvector."""
    b = create_brain(db_session, name="W"); db_session.flush()
    src = Source(brain_id=b.id, title="spec.md", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    # NOTE: we never set textsearch — it is GENERATED ALWAYS AS (to_tsvector('english', text)).
    db_session.add(Chunk(brain_id=b.id, source_id=src.id,
                         text="Orion uses error code ORI-429 for rate limiting", ordinal=0))
    db_session.flush()

    # The generated column matches a websearch query for the exact identifier.
    tsq = func.websearch_to_tsquery("english", "ORI-429")
    rows = db_session.execute(
        select(Chunk.id).where(Chunk.brain_id == b.id).where(Chunk.textsearch.op("@@")(tsq))
    ).all()
    assert len(rows) == 1


def test_lexical_search_finds_exact_identifier(db_session):
    """The whole point of the lexical arm: an exact code/identifier is retrieved verbatim."""
    from stoa.retrieval.lexical import lexical_search
    b = create_brain(db_session, name="W"); db_session.flush()
    src = Source(brain_id=b.id, title="spec.md", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    facts = [
        "Orion uses error code ORI-429 for rate limiting",
        "The team meets on Tuesdays to discuss roadmap",
        "Aurora is the system of record for customer data",
    ]
    for i, f in enumerate(facts):
        db_session.add(Chunk(brain_id=b.id, source_id=src.id, text=f, ordinal=i))
    db_session.flush()

    hits = lexical_search(db_session, [b.id], "ORI-429", k=8)
    assert hits, "exact identifier must be retrieved by the lexical arm"
    assert "ORI-429" in hits[0].text
    assert hits[0].kind == "chunk"
    assert hits[0].source_title == "spec.md"
    assert hits[0].brain_id == str(b.id)


def test_lexical_search_never_raises_on_raw_input(db_session):
    """websearch_to_tsquery tolerates operator/punctuation junk; lexical_search must not raise."""
    from stoa.retrieval.lexical import lexical_search
    b = create_brain(db_session, name="W"); db_session.flush()
    src = Source(brain_id=b.id, title="t.md", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    db_session.add(Chunk(brain_id=b.id, source_id=src.id, text="hello world", ordinal=0))
    db_session.flush()
    # Quotes, boolean-looking tokens, and stray punctuation must not throw.
    for q in ["", '"unterminated', "AND OR ((", "!!!", "  ", "foo & bar | baz"]:
        assert isinstance(lexical_search(db_session, [b.id], q, k=8), list)


def test_lexical_search_scopes_to_selected_brains(db_session):
    from stoa.retrieval.lexical import lexical_search
    b1 = create_brain(db_session, name="B1"); b2 = create_brain(db_session, name="B2")
    db_session.flush()
    for b in (b1, b2):
        s = Source(brain_id=b.id, title="t", storage_uri="file://x"); db_session.add(s); db_session.flush()
        db_session.add(Chunk(brain_id=b.id, source_id=s.id, text=f"widget alpha in {b.name}", ordinal=0))
    db_session.flush()
    hits = lexical_search(db_session, [b1.id], "widget alpha", k=10)
    assert hits and all(h.brain_id == str(b1.id) for h in hits)


def test_lexical_search_empty_on_no_match(db_session):
    from stoa.retrieval.lexical import lexical_search
    b = create_brain(db_session, name="W"); db_session.flush()
    src = Source(brain_id=b.id, title="t", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    db_session.add(Chunk(brain_id=b.id, source_id=src.id, text="completely unrelated content", ordinal=0))
    db_session.flush()
    assert lexical_search(db_session, [b.id], "nonexistent-term-xyz", k=8) == []


def test_lexical_search_finds_exact_term_in_natural_language_question(db_session):
    """Regression (real-loop bug): a NATURAL-LANGUAGE question must still find the chunk holding
    its exact term, even when the question's other words aren't in that chunk. websearch_to_tsquery
    AND-joins every content word, so 'What does error ORI-429 mean?' would require the chunk to also
    contain 'mean' — and miss. The lexical arm must use OR-of-terms (BM25-style) ranked by
    ts_rank_cd, so the term-bearing chunk is found and ranked first. The distractor (which shares
    'error'/'code' but NOT 'ORI-429') must rank below it, not above."""
    from stoa.retrieval.lexical import lexical_search
    b = create_brain(db_session, name="W"); db_session.flush()
    src = Source(brain_id=b.id, title="spec.md", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    facts = [
        "Orion uses error code ORI-429 for rate limiting",          # gold: has ORI-429
        "The Helios service defines its own error code families",   # distractor: 'error'+'code', no ORI-429
        "Weekly standup notes about the roadmap",                   # unrelated
    ]
    for i, f in enumerate(facts):
        db_session.add(Chunk(brain_id=b.id, source_id=src.id, text=f, ordinal=i))
    db_session.flush()

    hits = lexical_search(db_session, [b.id], "What does error ORI-429 mean?", k=8)
    assert hits, "natural-language question must still retrieve the exact-term chunk (OR-semantics)"
    assert "ORI-429" in hits[0].text, "the chunk holding the exact term must rank first"


def test_lexical_search_or_semantics_still_excludes_zero_overlap(db_session):
    """OR-semantics must widen recall WITHOUT matching chunks that share NO query term — a query
    whose terms appear in no chunk still returns nothing (no false-positive flood)."""
    from stoa.retrieval.lexical import lexical_search
    b = create_brain(db_session, name="W"); db_session.flush()
    src = Source(brain_id=b.id, title="t", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    db_session.add(Chunk(brain_id=b.id, source_id=src.id, text="apples bananas cherries", ordinal=0))
    db_session.flush()
    # none of these terms occur in the chunk → still empty even under OR
    assert lexical_search(db_session, [b.id], "What about zebras and umbrellas?", k=8) == []
