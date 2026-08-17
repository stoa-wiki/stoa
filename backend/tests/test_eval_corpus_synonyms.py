"""Mechanical integrity guard for the SYNONYM-referenced subgraph-recovery eval set (Feature G1 =
vector node-seeding). Mirrors tests/test_eval_corpus_multihop.py.

The construct: every query bridges TWO docs through a shared bridge entity. In the ESTABLISHING doc
the entity is introduced by its canonical NAME; in the SYNONYM doc the same entity is referred to ONLY
by a paraphrase — the canonical name string is ABSENT from the synonym doc. These tests prove that
construct holds by construction (canonical present in establishing, absent from synonym; paraphrase
present in synonym) and that every gold quote is a rebuild-stable verbatim anchor in its named source.
"""
from pathlib import Path

import yaml
from stoa.eval.fixtures import load_eval_set

ROOT = Path(__file__).resolve().parent.parent / "eval"
CORPUS = ROOT / "corpus_synonyms"
QUERIES = ROOT / "queries_synonyms.yaml"


def _norm(s: str) -> str:
    return " ".join((s or "").split()).casefold()


def _raw_queries():
    with open(QUERIES) as fh:
        raw = yaml.safe_load(fh) or {}
    return raw.get("queries", [])


def test_eval_set_loads_and_ids_unique_and_low_seed_k():
    es = load_eval_set(str(QUERIES))
    assert 17 <= len(es.queries) <= 25, f"want 17-25 queries, got {len(es.queries)}"
    ids = [q.id for q in es.queries]
    assert len(ids) == len(set(ids)), "query ids must be unique"
    assert es.seed_k <= 5, "gate corpus must score at low k (anti-saturation)"


def test_bridge_block_parsed_by_loader():
    """load_eval_set now parses the `bridge:` block into EvalQuery.bridge (it used to be dropped).
    Every synonym query carries one, and its establishing/synonym docs are both gold sources."""
    es = load_eval_set(str(QUERIES))
    for q in es.queries:
        assert q.bridge is not None, f"{q.id}: bridge block should be parsed, not dropped"
        assert q.bridge.canonical_name, f"{q.id}: bridge.canonical_name required"
        assert q.bridge.establishing_doc in q.relevant_source_ids, \
            f"{q.id}: establishing_doc must be a gold source"
        assert q.bridge.synonym_doc in q.relevant_source_ids, \
            f"{q.id}: synonym_doc must be a gold source"


def test_all_queries_are_multi_hop_with_two_docs():
    es = load_eval_set(str(QUERIES))
    allowed = {"transcript", "email", "spec", "narrative"}
    for q in es.queries:
        assert q.multi_hop, f"{q.id}: every synonym-bridge query must be multi_hop"
        assert q.content_type in allowed, f"{q.id}: content_type {q.content_type!r} not in {allowed}"
        assert len(q.relevant_source_ids) >= 2, f"{q.id}: must name BOTH establishing + synonym docs"
        assert q.gold_passages, f"{q.id}: must carry >=1 gold passage"


def test_every_relevant_source_resolves_to_a_corpus_file():
    es = load_eval_set(str(QUERIES))
    files = {p.name for p in CORPUS.glob("*.md")}
    for q in es.queries:
        for src in q.relevant_source_ids:
            assert src in files, f"{q.id}: relevant source {src} not in corpus_synonyms/"
        for g in q.gold_passages:
            assert g.source in files, f"{q.id}: gold passage source {g.source} not in corpus_synonyms/"


def test_every_gold_quote_is_verbatim_substring_of_its_source():
    """Every gold_passages.quote must appear verbatim in its named source, matched with the SAME
    whitespace-collapsing normalization the passage_recall metric uses (stoa.eval.metrics._normalize),
    so this guard mirrors how the harness substring-matches a gold quote into retrieved chunk text.
    Guards against a typo'd quote that would silently never match (passage_recall=0)."""
    from stoa.eval.metrics import _normalize
    es = load_eval_set(str(QUERIES))
    text_by_file = {p.name: _normalize(p.read_text()) for p in CORPUS.glob("*.md")}
    for q in es.queries:
        for g in q.gold_passages:
            assert _normalize(g.quote) in text_by_file[g.source], \
                f"{q.id}: gold quote not found verbatim in {g.source}: {g.quote!r}"


def test_bridge_integrity_synonym_construct():
    """The core construct, per query (read from raw YAML — load_eval_set drops the unknown `bridge`
    field): canonical_name IS present in establishing_doc, canonical_name is ABSENT from synonym_doc,
    synonym_phrase IS present in synonym_doc; establishing_doc != synonym_doc and both are gold."""
    text_by_file = {p.name: _norm(p.read_text()) for p in CORPUS.glob("*.md")}
    for q in _raw_queries():
        qid = q["id"]
        b = q["bridge"]
        canon = _norm(b["canonical_name"])
        syn = _norm(b["synonym_phrase"])
        est = b["establishing_doc"]
        syndoc = b["synonym_doc"]
        assert est != syndoc, f"{qid}: establishing_doc must differ from synonym_doc"
        assert est in q["relevant_source_ids"], f"{qid}: establishing_doc not in relevant_source_ids"
        assert syndoc in q["relevant_source_ids"], f"{qid}: synonym_doc not in relevant_source_ids"
        assert est in text_by_file, f"{qid}: establishing_doc {est} not in corpus_synonyms/"
        assert syndoc in text_by_file, f"{qid}: synonym_doc {syndoc} not in corpus_synonyms/"
        assert canon in text_by_file[est], \
            f"{qid}: canonical name {b['canonical_name']!r} absent from establishing doc {est}"
        assert canon not in text_by_file[syndoc], \
            f"{qid}: canonical name {b['canonical_name']!r} LEAKED into synonym doc {syndoc}"
        assert syn in text_by_file[syndoc], \
            f"{qid}: synonym phrase {b['synonym_phrase']!r} absent from synonym doc {syndoc}"


def test_corpus_synonyms_ingestable_doc_count():
    """Exactly the 12 intended synonym-corpus docs are ingestable (no stray notes/helper files)."""
    from stoa.eval.corpus import _is_corpus_file
    ingestable = [p for p in CORPUS.glob("*") if _is_corpus_file(p)]
    assert len(ingestable) == 12, \
        f"expected 12 ingestable docs, got {len(ingestable)}: {[p.name for p in ingestable]}"
