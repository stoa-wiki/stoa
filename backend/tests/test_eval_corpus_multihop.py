from collections import Counter
from pathlib import Path
from stoa.eval.fixtures import load_eval_set

ROOT = Path(__file__).resolve().parent.parent / "eval"
CORPUS = ROOT / "corpus_multihop"
QUERIES = ROOT / "queries_multihop.yaml"


def _norm(s: str) -> str:
    return " ".join((s or "").split()).casefold()


def test_eval_set_loads_and_ids_unique():
    es = load_eval_set(str(QUERIES))
    assert 30 <= len(es.queries) <= 60, f"want ~30-50 queries, got {len(es.queries)}"
    ids = [q.id for q in es.queries]
    assert len(ids) == len(set(ids))


def test_seed_k_is_low_for_anti_saturation():
    es = load_eval_set(str(QUERIES))
    assert es.seed_k <= 5, "gate corpus must score at low k (anti-saturation)"


def test_every_relevant_source_resolves_to_a_corpus_file():
    es = load_eval_set(str(QUERIES))
    files = {p.name for p in CORPUS.glob("*.md")}
    for q in es.queries:
        for src in q.relevant_source_ids:
            assert src in files, f"{q.id}: relevant source {src} not in corpus_multihop/"
        for g in q.gold_passages:
            assert g.source in files, f"{q.id}: gold passage source {g.source} not in corpus"


def test_every_gold_quote_is_verbatim_substring_of_its_source():
    es = load_eval_set(str(QUERIES))
    text_by_file = {p.name: _norm(p.read_text()) for p in CORPUS.glob("*.md")}
    for q in es.queries:
        for g in q.gold_passages:
            assert _norm(g.quote) in text_by_file[g.source], \
                f"{q.id}: gold quote not found verbatim in {g.source}: {g.quote!r}"


def test_corpus_multihop_ingestable_doc_count():
    """Only the intended corpus docs are ingestable; the _BRIDGES.md planning note is excluded
    (it co-locates bridge facts + null answers — ingesting it would defeat the multi-hop gate)."""
    from stoa.eval.corpus import _is_corpus_file
    ingestable = [p for p in CORPUS.glob("*") if _is_corpus_file(p)]
    assert len(ingestable) == 14, f"expected 14 ingestable docs, got {len(ingestable)}: {[p.name for p in ingestable]}"
    assert not any(p.name == "_BRIDGES.md" for p in ingestable)


def test_genre_axis_and_query_kinds_covered():
    es = load_eval_set(str(QUERIES))
    cts = Counter(q.content_type for q in es.queries)
    for genre in ("transcript", "email", "spec", "narrative"):
        assert cts.get(genre, 0) >= 2, f"need >=2 {genre} queries, got {cts.get(genre, 0)}"
    assert sum(1 for q in es.queries if q.multi_hop) >= 8, "need a real multi-hop slice"
    assert sum(1 for q in es.queries if q.no_answer_expected) >= 2, "need a null slice"
    assert sum(1 for q in es.queries if q.gold_passages) >= 10, "passage-level labels underused"


def test_new_queries_have_exact_substring_quotes():
    """Every gold_passages.quote must appear verbatim in its named corpus file (rebuild-stable
    anchor). Guards against a typo'd quote that would silently never match (passage_recall=0).

    Matching uses the SAME whitespace-collapsing normalization the passage_recall metric uses
    (`stoa.eval.metrics._normalize`), so this guard mirrors how the harness actually substring-
    matches a gold quote into retrieved chunk text. That tolerates benign markdown line-wrapping
    (a quote that wraps across a source line) — which the harness also tolerates — while still
    catching a real typo (a quote whose words don't appear in the file at all)."""
    from stoa.eval.metrics import _normalize
    es = load_eval_set(str(QUERIES))
    corpus = CORPUS
    assert len(es.queries) >= 39      # 32 existing + 10 new
    for q in es.queries:
        for gp in q.gold_passages:
            text = _normalize((corpus / gp.source).read_text())
            assert _normalize(gp.quote) in text, \
                f"{q.id}: quote not found verbatim in {gp.source!r}"
