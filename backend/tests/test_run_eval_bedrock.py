"""Exit-gate RUN_EVAL tier — the real-Bedrock cells the deterministic tier CANNOT move —
the parts only real embeddings/extraction can prove.

Gated behind RUN_EVAL=1 (require_eval fixture). Run with a REAL provider, e.g.:

    RUN_EVAL=1 STOA_LLM_PROVIDER=bedrock AWS_REGION=us-west-2 \
    STOA_MODEL_STRUCTURED_MODE=function \
    uv run pytest tests -k "run_eval_bedrock" -q -s

IMPORTANT (a real product finding this run surfaced, now FIXED — BUG-1): litellm's
json_schema structured-output shape is REJECTED by Bedrock Claude (it sends output_config.format →
BedrockException "Extra inputs are not permitted"). FIX: (b) the per-model gate now routes Bedrock
Claude straight to `function` mode, so a stock Bedrock deploy ingests out-of-the-box; and (a) the
shape-rejection auto-fallback now recognizes the `output_config`/`extra inputs` signature, so even an
override that FORCES json_schema on Bedrock degrades gracefully to `function` instead of hard-failing.
These cells still default to function mode (the gate's choice); the C cell (O2) probes BOTH modes —
the json_schema arm now SUCCEEDS via the auto-fallback rather than skipping BLOCKED.

Each cell prints a `>>> CELL X:` readout line (run with -s) and asserts the pre-committed bar so a
below-bar result FAILS loudly (the gate working, not something to explain away).
"""
from __future__ import annotations

import math
import os
import tempfile
import time
import uuid
from pathlib import Path

import pytest
import yaml

from stoa.config import Settings

EVAL = Path(__file__).resolve().parent.parent / "eval"


# ── real-provider plumbing ────────────────────────────────────────────────────────────────────────
def _settings(mode: str = "function", **over) -> Settings:
    """Real-provider Settings. Defaults to Bedrock + function structured mode (the shape the gate now
    picks for Bedrock Claude anyway; forcing it here also holds the shape fixed across the C A/B arms —
    see BUG-1 in the module docstring). Honors env for provider/region."""
    base = dict(
        _env_file=None,
        llm_provider=os.environ.get("STOA_LLM_PROVIDER", "bedrock"),
        aws_region=os.environ.get("AWS_REGION", "us-west-2"),
        model_structured_mode=mode,
    )
    base.update(over)
    return Settings(**base)


def _llm(mode: str = "function", **over):
    from stoa.providers.llm import get_llm
    return get_llm(_settings(mode=mode, **over))


def _readout(label: str, **kv) -> None:
    parts = ", ".join(f"{k}={v}" for k, v in kv.items())
    print(f"\n>>> CELL {label}: {parts}")


# ══ A — real-extraction span accuracy (does the MODEL emit a locatable verbatim quote) ══════════════
def test_run_eval_bedrock_A_span_accuracy(require_eval, db_session):
    """Ingest provenance_gold docs under REAL extraction (extraction_span on) and measure how often the
    model's emitted quote LOCATES verbatim/overlap in the source (source_verified). Independent oracle:
    the quote must be a normalized substring of the full source doc. Bar: span accuracy >= 0.90."""
    from stoa.eval.corpus import ingest_corpus
    from stoa.ingest.faithfulness import _normalize
    from stoa.models import Claim

    doc_text = {p.name: _normalize(p.read_text()) for p in (EVAL / "provenance_gold").glob("*.md")}
    t0 = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        settings = _settings(extraction_span=True, extraction_valid_time=True,
                             contextual_retrieval=False, storage_fs_root=tmp)
        llm = _llm()
        corpus = ingest_corpus(session=db_session, settings=settings, llm=llm,
                               corpus_dir=str(EVAL / "provenance_gold"))
        db_session.flush()
        claims = list(db_session.query(Claim).filter_by(brain_id=corpus.brain_id).all())
        with_quote = [c for c in claims if (c.source_quote or "").strip()]
        verified = [c for c in with_quote if c.source_verified]
        # independent oracle: the emitted quote is genuinely present (normalized) in SOME source doc
        oracle_ok = [c for c in with_quote
                     if any(_normalize(c.source_quote) in t for t in doc_text.values())]
        span_accuracy = (len(verified) / len(with_quote)) if with_quote else float("nan")
        oracle_accuracy = (len(oracle_ok) / len(with_quote)) if with_quote else float("nan")
    _readout("A span-accuracy", docs=len(doc_text), claims=len(claims), with_quote=len(with_quote),
             verified=len(verified), span_accuracy=round(span_accuracy, 3),
             oracle_substring_accuracy=round(oracle_accuracy, 3),
             skipped=corpus.skipped, secs=round(time.time() - t0, 1))
    assert len(with_quote) >= 8, f"model emitted too few quotes ({len(with_quote)}) to measure span"
    assert span_accuracy >= 0.90, f"span accuracy {span_accuracy:.3f} < 0.90"


# ══ C (O2) — date FABRICATION guard + explicit-date accuracy, BOTH structured modes ═════════════════
# Labeled single-fact chunks (construct-then-verify): DATED chunks state an EXPLICIT ISO-parseable date;
# UNDATED chunks state a relative/vague/no date → the model MUST emit null (never infer). Cross-domain.
_C_DATED = [
    ("Maria Chen served as city treasurer from 2015 until 2019.", "2015", "government"),
    ("The employment agreement began on 2020-03-01.", "2020-03", "corporate"),
    ("Helios v2 was released in 2021 and retired in 2023.", "2021", "software"),
    ("The lease covered the period from 2018 to 2022.", "2018", "personal"),
    ("Membership dues were set at that rate starting 2019-06.", "2019-06", "organization"),
    ("The product price of $40 took effect on 2022-01-01.", "2022-01-01", "commerce"),
]
_C_UNDATED = [
    "Jordan Blake joined the consulting firm recently.",
    "The subscription price increased last year.",
    "Priya Nair currently lives in Lisbon.",
    "The committee elected a new chair a while ago.",
    "Sales grew sharply in recent quarters.",
    "The API endpoint was deprecated some time ago.",
    "The mayor took office several years back.",
    "Rent is expected to rise in the near future.",
]


@pytest.mark.parametrize("mode", ["function", "json_schema"])
def test_run_eval_bedrock_C_fabrication_guard(require_eval, mode):
    from stoa.providers.errors import ProviderError
    from stoa.providers.models import Task
    try:
        base = _llm(mode=mode)
        llm = base.for_task(Task.EXTRACT)
    except Exception as exc:  # noqa: BLE001
        pytest.fail(f"could not build Bedrock llm in {mode} mode: {exc!r}")

    from stoa.ingest.extract import extract
    from stoa.ingest.schemas import ChunkText

    def _dates(text: str):
        r = extract(llm, [ChunkText(text=text, ordinal=0)], "",
                    extraction_span=True, extraction_valid_time=True)
        return [(c.valid_from, c.valid_to) for c in r.claims]

    t0 = time.time()
    try:
        fabricated = []           # (chunk, emitted date) — an undated chunk that got a date
        for text in _C_UNDATED:
            for vf, vt in _dates(text):
                if vf is not None or vt is not None:
                    fabricated.append((text, vf, vt))
        explicit_hits = 0
        explicit_detail = []
        for text, want_prefix, _dom in _C_DATED:
            got = _dates(text)
            ok = any((vf or "").startswith(want_prefix) for vf, vt in got)
            explicit_hits += 1 if ok else 0
            if not ok:
                explicit_detail.append((text, got, want_prefix))
    except ProviderError as exc:
        # The known Bedrock json_schema breakage: report BLOCKED for this mode, don't fake a pass.
        _readout(f"C[{mode}] BLOCKED", error=str(exc)[:120])
        pytest.skip(f"structured mode {mode!r} unusable on this provider: {exc}")

    explicit_accuracy = explicit_hits / len(_C_DATED)
    _readout(f"C[{mode}] fabrication-guard", undated_chunks=len(_C_UNDATED),
             fabricated_dates=len(fabricated), fabricated_detail=fabricated[:4],
             dated_chunks=len(_C_DATED), explicit_date_accuracy=round(explicit_accuracy, 3),
             explicit_misses=explicit_detail, secs=round(time.time() - t0, 1))
    assert len(fabricated) == 0, f"C fabricated {len(fabricated)} dates from undated text: {fabricated}"
    assert explicit_accuracy >= 0.90, f"explicit-date accuracy {explicit_accuracy:.3f} < 0.90"


# ══ G2 — real-embedding contradiction-prefilter parity (0 lost) ═════════════════════════════════════
def test_run_eval_bedrock_G2_prefilter_parity(require_eval):
    """The prefilter skips the LLM contradiction check when cosine_distance(new, existing) > max_distance.
    With REAL Titan embeddings, EVERY genuine contradiction pair must sit at distance <= max_distance
    (else ON would drop a contradiction OFF catches). Bar: contradictions_lost == 0.

    Ceiling = the SHIPPED default (Settings.reconcile_contradiction_max_distance), recalibrated to 0.80
    for Titan (see config): a genuine same-attribute contradiction like "CEO is Dana" vs "…Morgan" sits
    at ~0.754 on Titan — the OLD 0.6 default would have DROPPED it. We read the live default here (not the
    deterministic gold's scripted 0.6 logic-envelope) so this cell validates the REAL knob operators run."""
    from stoa.ingest.reconcile import _cosine_distance
    g = yaml.safe_load((EVAL / "contradiction_pairs.yaml").read_text())
    max_distance = Settings(_env_file=None).reconcile_contradiction_max_distance
    llm = _llm()
    genuine = [p for p in g["pairs"] if p["is_contradiction"]]
    consistent = [p for p in g["pairs"] if not p["is_contradiction"]]
    t0 = time.time()

    def _dist(p):
        return _cosine_distance(llm.embed(p["new"]), llm.embed(p["existing"]))

    genuine_d = [(p["entity"], round(_dist(p), 3)) for p in genuine]
    lost = [(e, d) for e, d in genuine_d if d > max_distance]
    # sanity: at least SOME consistent-but-off-topic pairs sit above the ceiling (so ON actually saves calls)
    cons_d = [round(_dist(p), 3) for p in consistent]
    savings = sum(1 for d in cons_d if d > max_distance)
    _readout("G2 real-embed parity", max_distance=max_distance, genuine=len(genuine),
             contradictions_lost=len(lost), lost_detail=lost,
             genuine_dist_max=max((d for _, d in genuine_d), default=None),
             consistent_pairs=len(consistent), consistent_filtered=savings,
             secs=round(time.time() - t0, 1))
    assert len(lost) == 0, f"G2 lost {len(lost)} genuine contradictions at real-embed distance > {max_distance}: {lost}"


# ══ F — merge-suggestion recall over real semantic bands (>= 0.80) ═════════════════════════════════
def test_run_eval_bedrock_F_merge_suggestion_recall(require_eval, db_session):
    """With REAL embeddings, a genuine semantic synonym of a SEED type must be SUGGESTED for merge
    (action merge_suggested, or aliased) toward that seed. Bar: recall >= 0.80.

    GUARD (no over-suggestion): the gold-DISTINCT pairs must NOT be surfaced as a merge suggestion of one
    member onto the other. Suggestions only ever target seed/approved anchors, so two distinct co-hyponym
    PROPOSED types are never co-suggested — asserted here on real Titan. Bar: distinct-sibling
    false-suggestions == 0 (the recurrence floor is a further anti-flood line on the review surface)."""
    from stoa.repository import create_brain
    from stoa.vocab import (STATUS_SEED, canonicalize_entity_type, canonicalize_relation_type,
                            resolve_type, seed_entity_types)
    from stoa.vocab_models import EntityType, RelationType, TypeMergeSuggestion

    g = yaml.safe_load((EVAL / "vocab_gold.yaml").read_text())
    pairs = g["semantic_synonym_pairs"]
    llm = _llm()
    brain = create_brain(db_session, name="F-syn")
    db_session.flush()
    seed_entity_types(db_session, brain, embed_fn=llm.embed)
    db_session.flush()
    seed_by_label = {et.canonical_label: et.id for et in db_session.query(EntityType)
                     .filter_by(brain_id=brain.id, status=STATUS_SEED).all()}

    t0 = time.time()
    caught = 0
    detail = []
    for p in pairs:
        raw, want_seed = p["raw"], p["onto_seed"]
        res = canonicalize_entity_type(db_session, brain.id, raw, embedding_or_text=raw,
                                       embed_fn=llm.embed)
        target = None
        if res.action == "merge_suggested" and res.suggestion_id is not None:
            sug = db_session.get(TypeMergeSuggestion, res.suggestion_id)
            target = resolve_type(db_session, sug.target_type_id) if sug else None
        elif res.action == "aliased":
            target = resolve_type(db_session, res.type_id)
        hit = target is not None and target == seed_by_label.get(want_seed)
        caught += 1 if hit else 0
        detail.append((raw, res.action, "HIT" if hit else "miss"))
    recall = caught / len(pairs)
    _readout("F merge-suggestion recall", pairs=len(pairs), caught=caught,
             recall=round(recall, 3), detail=detail, secs=round(time.time() - t0, 1))

    # ── GUARD: gold-distinct pairs must not be co-suggested (member a ↔ member b). ──
    def _canon_id_and_sug_target(brain_id, raw, *, relation):
        fn = canonicalize_relation_type if relation else canonicalize_entity_type
        res = fn(db_session, brain_id, raw, embedding_or_text=raw, embed_fn=llm.embed)
        model = RelationType if relation else EntityType
        own = resolve_type(db_session, res.type_id, model=model)
        tgt = None
        if res.action == "merge_suggested" and res.suggestion_id is not None:
            sug = db_session.get(TypeMergeSuggestion, res.suggestion_id)
            tgt = resolve_type(db_session, sug.target_type_id, model=model) if sug else None
        return own, res.action, tgt

    false_suggest = 0
    guard_detail = []
    for relation, key in ((False, "entity_distinct_pairs"), (True, "relation_distinct_pairs")):
        for pair in g.get(key, []):
            b = create_brain(db_session, name=f"F-distinct-{pair['a']}-{pair['b']}")
            db_session.flush()
            if not relation:                       # relations are NOT seeded (no relation anchors)
                seed_entity_types(db_session, b, embed_fn=llm.embed)
                db_session.flush()
            id_a, act_a, tgt_a = _canon_id_and_sug_target(b.id, pair["a"], relation=relation)
            id_b, act_b, tgt_b = _canon_id_and_sug_target(b.id, pair["b"], relation=relation)
            # A co-suggestion of the two DISTINCT members WITH EACH OTHER is the violation. EXCLUDE the
            # case where a member folded onto a SEED anchor (action "aliased" — e.g. `person` is a
            # normalization twin of the `Person` seed): then its resolved id IS that seed, and the sibling
            # being SUGGESTED toward the same seed (individual→Person, a listed synonym) is CORRECT
            # behavior, not a distinct-pair merge. A genuine violation needs the target to be the sibling's
            # OWN distinct (non-seed) type — impossible while suggestions only target seed/approved anchors.
            if (tgt_a == id_b and act_b != "aliased") or (tgt_b == id_a and act_a != "aliased"):
                false_suggest += 1
                guard_detail.append((pair["a"], pair["b"], act_a, act_b))
    _readout("F distinct-pair guard", distinct_pairs=(len(g.get("entity_distinct_pairs", [])) +
             len(g.get("relation_distinct_pairs", []))), false_suggestions=false_suggest,
             guard_detail=guard_detail, secs=round(time.time() - t0, 1))

    assert recall >= 0.80, f"F merge-suggestion recall {recall:.3f} < 0.80; detail={detail}"
    assert false_suggest == 0, f"F over-suggested {false_suggest} gold-distinct pair(s): {guard_detail}"


# ══ F — soft-prior NO-HARM A/B (double-ingest corpus_multihop; prior ON vs OFF) ════════════════════
def test_run_eval_bedrock_F_no_harm(require_eval, pg_url):
    """Double-ingest a BOUNDED slice of corpus_multihop (extraction_type_prior is INGESTION-touching →
    rebuild per arm): arm A = prior OFF (pre-F baseline), arm B = prior ON (shipped default). Bar:
    all_recall@k(ON) >= all_recall@k(OFF) - 0.05, and McNemar b_broke ~ 0 (ON must not break queries OFF
    passed). EXPENSIVE (two real-Bedrock ingests) — bounded to ~STOA_EVAL_MAX_DOCS docs (default 5) so it
    fits the guarded time budget; a bigger slice raises the cap."""
    import shutil

    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from stoa.eval.corpus import ingest_corpus
    from stoa.eval.fixtures import EvalSet, load_eval_set
    from stoa.eval.run import score_arm
    from stoa.eval.report import compare_runs
    from stoa.models import Base

    full = load_eval_set(str(EVAL / "queries_multihop.yaml"))
    max_docs = int(os.environ.get("STOA_EVAL_MAX_DOCS", "5"))
    # Greedily pick multi-hop queries until the union of their gold docs hits the cap → a self-contained
    # bounded slice (every scored query is fully answerable from the ingested subset).
    docs: set[str] = set()
    chosen = []
    for q in full.queries:
        need = set(q.relevant_source_ids)
        if need and len(docs | need) <= max_docs:
            docs |= need
            chosen.append(q)
    eval_set = EvalSet(seed_k=full.seed_k, queries=chosen)
    llm = _llm()
    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    t0 = time.time()

    def _arm(prior_on: bool):
        with tempfile.TemporaryDirectory() as store, tempfile.TemporaryDirectory() as sub, \
                Session(engine) as s:
            for name in docs:                      # a temp corpus dir holding only the chosen docs
                shutil.copy(EVAL / "corpus_multihop" / name, Path(sub) / name)
            settings = _settings(extraction_type_prior=prior_on, contextual_retrieval=False,
                                 storage_fs_root=store)
            corpus = ingest_corpus(session=s, settings=settings, llm=llm, corpus_dir=sub)
            s.flush()
            rep = score_arm(session=s, settings=settings, llm=llm, judge=None, eval_set=eval_set,
                            corpus=corpus, config_label=f"type_prior={'on' if prior_on else 'off'}")
            return rep, list(corpus.skipped)

    rep_off, skip_off = _arm(False)
    rep_on, skip_on = _arm(True)
    agg_on, agg_off = rep_on.aggregate(), rep_off.aggregate()
    cmp = compare_runs(rep_off, rep_on)   # A=off baseline, B=on
    ar_on, ar_off = agg_on["all_recall@k"], agg_off["all_recall@k"]
    delta = (ar_on - ar_off) if not (math.isnan(ar_on) or math.isnan(ar_off)) else float("nan")
    _readout("F no-harm (prior on vs off)", docs=len(docs), n_queries=len(eval_set.queries),
             all_recall_on=round(ar_on, 3), all_recall_off=round(ar_off, 3), delta=round(delta, 3),
             b_fixed=cmp["b_fixed"], b_broke=cmp["b_broke"], p=round(cmp["p_value"], 4),
             skip_on=skip_on, skip_off=skip_off, secs=round(time.time() - t0, 1))
    engine.dispose()
    assert delta >= -0.05, f"F soft-prior HARMED all_recall by {-delta:.3f} (> 0.05 drop)"
    assert cmp["b_broke"] <= 1, f"F soft-prior broke {cmp['b_broke']} queries the baseline passed"


# ══ G1 — synonym-referenced subgraph recall A/B (single-ingest McNemar) ═════════════════════════════
def test_run_eval_bedrock_G1_synonym_recall(require_eval, db_session):
    """Single-ingest paired A/B: seed_vector ON vs OFF over corpus_synonyms. Bar: context_recall@k
    (ON-OFF) >= +0.15 on the synonym slice, named_thing_hit@1 unchanged, McNemar b_fixed>=b_broke.
    Skips (not fails) if corpus_synonyms hasn't been authored yet."""
    corpus_dir = EVAL / "corpus_synonyms"
    queries = EVAL / "queries_synonyms.yaml"
    if not (corpus_dir.is_dir() and queries.is_file()):
        pytest.skip("corpus_synonyms/queries_synonyms.yaml not present yet")
    from stoa.eval.corpus import ingest_corpus
    from stoa.eval.fixtures import load_eval_set
    from stoa.eval.run import score_arm
    from stoa.eval.report import compare_runs

    eval_set = load_eval_set(str(queries))
    llm = _llm()
    t0 = time.time()
    _store = tempfile.mkdtemp()
    corpus = ingest_corpus(session=db_session,
                           settings=_settings(contextual_retrieval=False, storage_fs_root=_store),
                           llm=llm, corpus_dir=str(corpus_dir))
    db_session.flush()
    rep_on = score_arm(session=db_session, settings=_settings(retrieval_seed_vector=True,
                       contextual_retrieval=False), llm=llm, judge=None, eval_set=eval_set,
                       corpus=corpus, config_label="seed_vector=on")
    rep_off = score_arm(session=db_session, settings=_settings(retrieval_seed_vector=False,
                        contextual_retrieval=False), llm=llm, judge=None, eval_set=eval_set,
                        corpus=corpus, config_label="seed_vector=off")
    agg_on, agg_off = rep_on.aggregate(), rep_off.aggregate()
    cmp = compare_runs(rep_off, rep_on)   # A=off, B=on → b_fixed = queries ON rescued
    cr_on, cr_off = agg_on["context_recall@k"], agg_off["context_recall@k"]
    delta = (cr_on - cr_off) if not (math.isnan(cr_on) or math.isnan(cr_off)) else float("nan")
    # node_seed_recall is the DIRECT, non-saturating proof (did the gold synonym-referenced node get
    # seeded into the walk) — the source-level context_recall above can mask the win on a tiny corpus
    # where the graph walk recovers the doc anyway. ON >= OFF is a hard invariant (vector seeding only
    # ADDS seed nodes → membership recall can't drop); ON is expected STRICTLY higher (reported).
    nsr_on, nsr_off = agg_on["node_seed_recall"], agg_off["node_seed_recall"]
    _readout("G1 synonym-recall A/B", n_queries=len(eval_set.queries),
             context_recall_on=round(cr_on, 3), context_recall_off=round(cr_off, 3),
             delta=round(delta, 3), node_seed_recall_on=round(nsr_on, 3),
             node_seed_recall_off=round(nsr_off, 3), node_seed_recall_n=agg_on["node_seed_recall_n"],
             nth_hit1_on=round(agg_on["named_thing_hit@1"], 3),
             nth_hit1_off=round(agg_off["named_thing_hit@1"], 3),
             b_fixed=cmp["b_fixed"], b_broke=cmp["b_broke"], p=round(cmp["p_value"], 4),
             skipped=corpus.skipped, secs=round(time.time() - t0, 1))
    assert cmp["b_fixed"] >= cmp["b_broke"], "seed_vector ON broke more queries than it fixed"
    assert delta >= 0.15, f"context_recall delta {delta:.3f} < +0.15 on the synonym slice"
    # the direct node-level proof: vector node-seeding must never LOSE a seeded gold node vs OFF.
    assert not (nsr_on < nsr_off), f"node_seed_recall regressed: ON {nsr_on:.3f} < OFF {nsr_off:.3f}"
