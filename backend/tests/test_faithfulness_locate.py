"""The DETERMINISTIC faithfulness locate — the hallucination detector.

Locate the extractor's verbatim quote in its source chunk text: exact substring → precise phrase
span (verified); whitespace/case-tolerant fuzzy → the CONTAINING SENTENCE span (verified); if it
cannot be located → NOT verified (a likely fabrication → flagged, never silently trusted). Pure
function, no DB/LLM."""
from stoa.ingest.faithfulness import QuoteLocation, locate_quote
from stoa.ingest.schemas import ChunkText


def _ch(text: str, ordinal: int = 0) -> ChunkText:
    return ChunkText(text=text, ordinal=ordinal)


def test_exact_substring_returns_precise_phrase_span_verified():
    chunk = _ch("Alice joined Acme in 2020. She leads the platform team.", ordinal=3)
    loc = locate_quote("Alice joined Acme in 2020", [chunk])
    assert isinstance(loc, QuoteLocation)
    assert loc.verified is True
    assert loc.ordinal == 3
    # exact → the exact phrase span (not the whole sentence)
    assert chunk.text[loc.start:loc.end] == "Alice joined Acme in 2020"


def test_exact_match_found_in_the_correct_chunk_of_many():
    c0 = _ch("Totally unrelated preamble.", ordinal=0)
    c1 = _ch("The rocket reached orbit on Tuesday.", ordinal=1)
    loc = locate_quote("reached orbit on Tuesday", [c0, c1])
    assert loc.verified is True
    assert loc.ordinal == 1
    assert c1.text[loc.start:loc.end] == "reached orbit on Tuesday"


def test_fuzzy_whitespace_and_case_locates_the_containing_sentence():
    # The quote differs only by case + collapsed whitespace, so it is NOT an exact substring.
    chunk = _ch("The Board met in London.  Dana was appointed CEO in 2021. The end.", ordinal=0)
    loc = locate_quote("dana   was appointed ceo in 2021", [chunk])
    assert loc.verified is True
    assert loc.ordinal == 0
    # fuzzy → the containing-sentence granularity (fork #6, owner-locked)
    assert chunk.text[loc.start:loc.end] == "Dana was appointed CEO in 2021."


def test_unlocatable_quote_is_flagged_not_verified():
    chunk = _ch("Alice joined Acme in 2020.", ordinal=0)
    loc = locate_quote("Bob founded Globex in 1999", [chunk])
    assert loc.verified is False
    assert loc.ordinal is None
    assert loc.start is None and loc.end is None


def test_empty_quote_is_not_verified():
    loc = locate_quote("   ", [_ch("something here", 0)])
    assert loc.verified is False
