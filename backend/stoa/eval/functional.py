"""Functional exit gate — the DETERMINISTIC tier (Arm 1, functional/data validation).

Per-capability gate functions (F, G2, B1, A, C) that each return the existing `GateResult`
(mirroring baseline.py::correctness_gate/judge_floor_gate), plus the measurement DRIVERS that run each
feature's real code against the tailored synthetic gold under `eval/` and the `run_functional_gate`
orchestrator + `render_functional_gate` readout wired into the `stoa eval functional-gate` CLI subcommand.

TWO parts per capability:
  * a PURE gate function `<x>_gate(metrics) -> GateResult` that applies the PRE-COMMITTED bars (below;
    cli.py aliases these as `_FUNCTIONAL_*` beside `_M1_*`). No provider, no DB — trivially unit-testable.
  * a `measure_<x>(...)` DRIVER that runs the real feature code on the gold and returns the metrics dict.

Honest limits: the `fake` hash embedder has no semantic judgement, so the
deterministic tier validates LOGIC/ARITHMETIC exactly and CHEAPLY — it CANNOT move the parts only real
Bedrock embeddings/extraction can (G1 synonym recall, F soft-prior no-harm + merge-suggestion recall, A
real-extraction span accuracy, C real-extraction fabrication, G2 real-embedding parity). Those are the
RUN_EVAL cells, flagged NOT-run per feature in `run_eval` + the module-level `RUN_EVAL_CELLS`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from stoa.eval.baseline import GateResult

# ── PRE-COMMITTED BARS (source of truth; cli.py re-pins these as _FUNCTIONAL_* beside _M1_*). ──────────
# A measured below-bar result is the gate WORKING, not something to explain away.
F_OVERMERGE_MAX = 0                 # hard: 0 auto-merges on a gold-DISTINCT pair
F_AUTOMERGE_PRECISION_MIN = 1.0     # hard: every auto-alias is a true normalization twin
G2_CONTRADICTIONS_LOST_MAX = 0      # hard: ON loses no contradiction OFF catches
G2_CALL_REDUCTION_MIN = 0.40        # SOFT / reported (not a hard gate)
G2_FALSE_FLAGS_MAX = 0              # hard: ON must not flag a consistent-but-close pair
B1_DETECTION_MIN = 1.0              # hard: 100% tamper detection
B1_FALSE_ALARM_MAX = 0.0            # hard: 0% honest false-alarm
A_SPAN_ACCURACY_MIN = 0.90          # hard (exact-or-overlap)
A_HALLUCINATION_CATCH_MIN = 0.90    # hard
A_FALSE_FLAG_MAX = 0.05             # hard
C_DECISION_ACCURACY_MIN = 0.90      # reported overall; the per-type min is the overfit-guard hard bar
C_PER_TYPE_ACCURACY_MIN = 0.90      # hard: >= 0.90 for EVERY fact type (overfit guard)
C_DEGRADE_PARITY_MIN = 1.0          # hard: 100% degradation parity vs today's supersede
C_FABRICATED_DATES_MAX = 0          # hard: never infer a date from a relative/vague string

# RUN_EVAL cells this deterministic tier does NOT cover — the orchestrator's separate real-Bedrock run.
RUN_EVAL_CELLS = [
    "G1 synonym-referenced subgraph recall — needs real embeddings. The DIRECT proof is the "
    "node_seed_recall metric (did the query's gold synonym-referenced node get seeded into the PPR "
    "walk) — non-saturating, so it moves even when the source-level walk recovers the doc anyway. "
    "Run: `RUN_EVAL=1 stoa eval compare --seed-vector-a on --seed-vector-b off "
    "--queries eval/queries_synonyms.yaml --corpus eval/corpus_synonyms` (single-ingest McNemar); "
    "expect node_seed_recall HIGHER with seed-vector ON than OFF.",
    "F soft-prior NO-HARM A/B — run the pre-F baseline vs F on corpus_multihop under RUN_EVAL "
    "(all_recall@k >= baseline-0.05, paired McNemar b_broke~0).",
    "F merge-suggestion recall >= 0.80 — needs real semantic embedding bands (the fake hash embedder "
    "can't); RUN_EVAL over vocab_gold's semantic-synonym pairs.",
    "A real-extraction span accuracy >= 0.90 — does the MODEL emit a correct verbatim quote; RUN_EVAL "
    "ingest of provenance_gold under real Bedrock, then locate.",
    "C real-extraction fabrication == 0 — strict-mode date extraction must emit null for an undated "
    "claim (O2); RUN_EVAL two-mode A/B on valid_time_gold.",
    "G2 real-embedding parity (O8) — ON catches the same genuine contradiction OFF does under a real "
    "semantic embedder; RUN_EVAL confirms the deterministic parity proven here.",
]


@dataclass
class FunctionalGateResult:
    """One feature's gate outcome: the existing GateResult (pass/fail + violations) plus the measured
    numbers for the readout, and the RUN_EVAL cell(s) this deterministic result does NOT cover."""
    feature: str            # "F" | "G2" | "B1" | "A" | "C"
    title: str
    gate: GateResult
    metrics: dict = field(default_factory=dict)
    run_eval: list[str] = field(default_factory=list)
    note: str = ""


def _finite(x) -> bool:
    return isinstance(x, (int, float)) and not (isinstance(x, float) and math.isnan(x))


# ── F — canonicalization precision/recall (deterministic logic half) ────────────────────────────────
def f_gate(m: dict) -> GateResult:
    v: list[str] = []
    if m.get("overmerge_count", 0) > F_OVERMERGE_MAX:
        v.append(f"F over-merge on gold-distinct pairs: {m['overmerge_count']} > {F_OVERMERGE_MAX} "
                 f"(distinct concepts/directions were auto-merged): {m.get('overmerge_detail', '')}".strip())
    prec = m.get("automerge_precision")
    if _finite(prec) and prec < F_AUTOMERGE_PRECISION_MIN:
        v.append(f"F auto-merge precision {prec:.3f} < {F_AUTOMERGE_PRECISION_MIN} "
                 f"(a non-twin was auto-aliased): {m.get('precision_detail', '')}".strip())
    if m.get("cross_domain_parity") is False:
        v.append(f"F cross-domain parity FAILED (a domain behaves differently): "
                 f"{m.get('parity_detail', '')}".strip())
    return GateResult(passed=not v, violations=v)


# ── G2 — contradiction pre-filter parity (deterministic differential) ────────────────────────────────
def g2_gate(m: dict) -> GateResult:
    v: list[str] = []
    lost = m.get("contradictions_lost", 0)
    if lost > G2_CONTRADICTIONS_LOST_MAX:
        v.append(f"G2 contradictions_lost {lost} > {G2_CONTRADICTIONS_LOST_MAX} "
                 f"(ON dropped a contradiction OFF caught): {m.get('lost_detail', '')}".strip())
    ff = m.get("false_flags", 0)
    if ff > G2_FALSE_FLAGS_MAX:
        v.append(f"G2 false_flags {ff} > {G2_FALSE_FLAGS_MAX} (ON flagged a consistent-but-close pair)")
    return GateResult(passed=not v, violations=v)


# ── B1 — tamper/deletion-evident seal (deterministic + DB-backed) ───────────────────────────────────
def b1_gate(m: dict) -> GateResult:
    v: list[str] = []
    det = m.get("detection_rate", 0.0)
    if not _finite(det) or det < B1_DETECTION_MIN:
        v.append(f"B1 tamper detection {det:.3f} < {B1_DETECTION_MIN} "
                 f"({m.get('must_fail_detected', '?')}/{m.get('must_fail_total', '?')} caught): "
                 f"{m.get('missed_detail', '')}".strip())
    fa = m.get("false_alarm_rate", 0.0)
    if not _finite(fa) or fa > B1_FALSE_ALARM_MAX:
        v.append(f"B1 honest false-alarm {fa:.3f} > {B1_FALSE_ALARM_MAX} "
                 f"({m.get('must_clean_false_alarms', '?')}/{m.get('must_clean_total', '?')}): "
                 f"{m.get('false_alarm_detail', '')}".strip())
    if m.get("reason_mismatches", 0) > 0:
        v.append(f"B1 wrong ChainVerification.reason on {m['reason_mismatches']} case(s): "
                 f"{m.get('reason_detail', '')}".strip())
    return GateResult(passed=not v, violations=v)


# ── A — source-span + faithfulness (deterministic locate half) ──────────────────────────────────────
def a_gate(m: dict) -> GateResult:
    v: list[str] = []
    sa = m.get("span_accuracy")
    if not _finite(sa) or sa < A_SPAN_ACCURACY_MIN:
        v.append(f"A span accuracy {sa:.3f} < {A_SPAN_ACCURACY_MIN} (exact-or-overlap): "
                 f"{m.get('span_detail', '')}".strip())
    hc = m.get("hallucination_catch")
    if not _finite(hc) or hc < A_HALLUCINATION_CATCH_MIN:
        v.append(f"A hallucination catch {hc:.3f} < {A_HALLUCINATION_CATCH_MIN}: "
                 f"{m.get('hallucination_detail', '')}".strip())
    ff = m.get("false_flag_rate")
    if not _finite(ff) or ff > A_FALSE_FLAG_MAX:
        v.append(f"A false-flag rate {ff:.3f} > {A_FALSE_FLAG_MAX} (an honest quote wrongly flagged): "
                 f"{m.get('false_flag_detail', '')}".strip())
    return GateResult(passed=not v, violations=v)


# ── C — bitemporal-lite valid-time (deterministic decision logic) ───────────────────────────────────
def c_gate(m: dict) -> GateResult:
    v: list[str] = []
    mpt = m.get("min_per_type_accuracy")
    if not _finite(mpt) or mpt < C_PER_TYPE_ACCURACY_MIN:
        v.append(f"C per-type decision accuracy min {mpt:.3f} < {C_PER_TYPE_ACCURACY_MIN} "
                 f"(overfit guard — a fact type is below bar): {m.get('per_type', {})}")
    dp = m.get("degrade_parity")
    if not _finite(dp) or dp < C_DEGRADE_PARITY_MIN:
        v.append(f"C degradation parity {dp:.3f} < {C_DEGRADE_PARITY_MIN} "
                 f"(an undated pair did NOT degrade to today's supersede): {m.get('degrade_detail', '')}".strip())
    if m.get("fabricated_dates", 0) > C_FABRICATED_DATES_MAX:
        v.append(f"C fabricated-dates {m['fabricated_dates']} > {C_FABRICATED_DATES_MAX} "
                 f"(a relative/vague string parsed to a date): {m.get('fabricated_detail', '')}".strip())
    if m.get("explicit_parse_failures", 0) > 0:
        v.append(f"C explicit-date control: {m['explicit_parse_failures']} real ISO date(s) failed to "
                 f"parse (the fabrication guard must not reject everything): {m.get('explicit_detail', '')}".strip())
    return GateResult(passed=not v, violations=v)


def all_passed(results: list[FunctionalGateResult]) -> bool:
    return all(r.gate.passed for r in results)


# ══════════════════════════════════════════════════════════════════════════════════════════════════
# MEASUREMENT DRIVERS — run each feature's REAL code against the tailored gold and return the metrics.
# ══════════════════════════════════════════════════════════════════════════════════════════════════
import importlib.util  # noqa: E402
import math as _math  # noqa: E402

import yaml  # noqa: E402


def _load_yaml(path: Path) -> dict:
    with open(path) as fh:
        return yaml.safe_load(fh) or {}


def _load_fixture_module(path: Path):
    """Import the data-adjacent event_tamper_fixture.py by file path (eval/ is not a package)."""
    spec = importlib.util.spec_from_file_location("_functional_event_tamper_fixture", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── F driver ─────────────────────────────────────────────────────────────────────────────────────
def _seed_brain(session):
    from stoa.providers.llm import FakeLLM
    from stoa.repository import create_brain
    from stoa.vocab import seed_entity_types
    b = create_brain(session, name="functional-F")
    session.flush()
    seed_entity_types(session, b, embed_fn=FakeLLM(responses=[""]).embed)
    session.flush()
    return b


def measure_f(session, eval_dir: str) -> dict:
    """Drive vocab.canonicalize_entity_type / canonicalize_relation_type / normalize on vocab_gold. The
    fake hash embedder is near-orthogonal for distinct labels, so the ONLY auto-merge that can fire is
    the DETERMINISTIC normalization-twin fold — exactly what this deterministic tier validates."""
    from stoa.providers.llm import FakeLLM
    from stoa.vocab import (canonicalize_entity_type, canonicalize_relation_type, normalize,
                            resolve_type)
    from stoa.vocab_models import EntityType, RelationType

    gold = _load_yaml(Path(eval_dir) / "vocab_gold.yaml")
    fake = FakeLLM(responses=[""])

    def _canon(session, brain_id, raw, *, relation: bool):
        fn = canonicalize_relation_type if relation else canonicalize_entity_type
        return fn(session, brain_id, raw, embedding_or_text=raw, embed_fn=fake.embed)

    def _survivor(res, *, relation: bool):
        return resolve_type(session, res.type_id, model=RelationType if relation else EntityType)

    # (1) twin folding — every group's members must land on ONE canonical type id.
    twins_total = twins_folded = 0
    twin_fail = []
    for relation, key in ((False, "entity_twin_groups"), (True, "relation_twin_groups")):
        for grp in gold.get(key, []):
            twins_total += 1
            b = _seed_brain(session)
            ids = {_survivor(_canon(session, b.id, m, relation=relation), relation=relation)
                   for m in grp["members"]}
            if len(ids) == 1:
                twins_folded += 1
            else:
                twin_fail.append(f"{grp['family']}({grp.get('domain')}): {len(ids)} types, members={grp['members']}")

    # (2) over-merge on gold-distinct — a distinct pair must NOT collapse to one type. Per domain, too.
    overmerge = 0
    overmerge_detail = []
    per_domain_over = {}
    for relation, key in ((False, "entity_distinct_pairs"), (True, "relation_distinct_pairs")):
        for pair in gold.get(key, []):
            b = _seed_brain(session)
            ida = _survivor(_canon(session, b.id, pair["a"], relation=relation), relation=relation)
            idb = _survivor(_canon(session, b.id, pair["b"], relation=relation), relation=relation)
            dom = pair.get("domain", "?")
            per_domain_over.setdefault(dom, 0)
            if ida == idb:
                overmerge += 1
                per_domain_over[dom] += 1
                overmerge_detail.append(f"{pair['a']}=={pair['b']} ({dom})")

    # (3) auto-merge precision — every 'aliased' outcome over the census must be a true normalization
    #     twin of its target. per-domain twin/distinct behaviour drives the cross-domain parity flag.
    b = _seed_brain(session)
    aliased = good_aliases = 0
    precision_detail = []
    label_domains = set()
    for lab in gold.get("labels", []):
        label_domains.add(lab.get("domain"))
        res = canonicalize_entity_type(session, b.id, lab["raw"], embedding_or_text=lab["raw"],
                                       embed_fn=fake.embed)
        if res.action == "aliased":
            aliased += 1
            target = session.get(EntityType, res.type_id)
            if target is not None and normalize(lab["raw"]) == normalize(target.canonical_label):
                good_aliases += 1
            else:
                precision_detail.append(
                    f"{lab['raw']} -> {getattr(target, 'canonical_label', '?')} (NOT a twin)")
    automerge_precision = 1.0 if aliased == 0 else good_aliases / aliased

    # cross-domain parity: the SAME logic ran over every domain — parity holds iff every domain has 0
    # over-merges AND every twin group folded (a domain-specific code path would break one domain only).
    domains = set(gold.get("domains", [])) | label_domains
    parity = (overmerge == 0) and (twins_folded == twins_total)
    parity_detail = "" if parity else f"over-merges by domain={per_domain_over}; twin_fails={twin_fail}"

    return {
        "overmerge_count": overmerge, "overmerge_detail": "; ".join(overmerge_detail),
        "automerge_precision": automerge_precision, "precision_detail": "; ".join(precision_detail),
        "cross_domain_parity": parity, "parity_detail": parity_detail,
        "twins_folded": twins_folded, "twins_total": twins_total, "twin_fail": twin_fail,
        "aliased": aliased, "domains": sorted(d for d in domains if d),
        "labels_census": len(gold.get("labels", [])),
    }


# ── G2 driver ────────────────────────────────────────────────────────────────────────────────────
def _basis(dim: int, idx: int) -> list[float]:
    v = [0.0] * dim
    v[idx] = 1.0
    return v


def _vec_at_distance(dim: int, base_idx: int, off_idx: int, distance: float) -> list[float]:
    """A unit vector whose cosine DISTANCE to basis(base_idx) is exactly `distance` (component `cos` on
    base_idx, `sin` on the orthogonal off_idx). cosine_similarity = cos = 1-distance."""
    cos = 1.0 - distance
    sin = _math.sqrt(max(0.0, 1.0 - cos * cos))
    v = [0.0] * dim
    v[base_idx] = cos
    v[off_idx] = sin
    return v


def measure_g2(session, eval_dir: str) -> dict:
    """Direct differential: run reconcile twice (prefilter OFF vs ON) over the SAME in-memory claim set
    with a scripted embedder that reproduces each pair's designed cosine distance + a scripted CONTRADICTS
    verdict. Proves ON loses no contradiction OFF catches, and reports the LLM-call reduction."""
    from stoa.config import Settings
    from stoa.ingest.reconcile import reconcile
    from stoa.ingest.schemas import ExtractedClaim, ExtractionResult
    from stoa.models import Claim, Node
    from stoa.providers.llm import FakeLLM
    from stoa.repository import create_brain

    gold = _load_yaml(Path(eval_dir) / "contradiction_pairs.yaml")
    pairs = gold["pairs"]
    DIM = 1024

    # Build the scripted vector table: each distinct EXISTING text -> its own base dim; each NEW text ->
    # a vector at its designed distance from ITS existing's base (a fresh off dim per pair keeps news
    # from interfering; different nodes are never cross-compared anyway).
    base_of: dict[str, int] = {}
    vectors: dict[str, list[float]] = {}
    contradictions: list[tuple[str, str]] = []
    OFF = 200  # off-dim region, disjoint from the base region (< #distinct existing)
    for i, p in enumerate(pairs):
        e, n = p["existing"], p["new"]
        if e not in base_of:
            base_of[e] = len(base_of)
            vectors[e] = _basis(DIM, base_of[e])
        vectors[n] = _vec_at_distance(DIM, base_of[e], OFF + i, float(p["distance"]))
        if p["is_contradiction"]:
            contradictions.append((e, n))

    class _ScriptedLLM(FakeLLM):
        def __init__(self):
            super().__init__(responses=[], embed_dim=DIM)
            self.calls = 0

        def embed(self, text: str) -> list[float]:
            v = vectors.get(text)
            return v if v is not None else super().embed(text)

        def complete(self, prompt: str) -> str:
            self.calls += 1
            for old, new in contradictions:
                if old in prompt and new in prompt:
                    return "CONTRADICTS"
            return "CONSISTENT"

    # One brain: a UNIQUE entity per pair (one existing active claim each -> new compares to exactly it).
    brain = create_brain(session, name="functional-G2")
    session.flush()
    for i, p in enumerate(pairs):
        node = Node(brain_id=brain.id, name=f"g2_entity_{i}", type="entity")
        session.add(node)
        session.flush()
        session.add(Claim(brain_id=brain.id, node_id=node.id, text=p["existing"], status="active"))
    session.flush()

    extraction = ExtractionResult(
        claims=[ExtractedClaim(entity=f"g2_entity_{i}", text=p["new"]) for i, p in enumerate(pairs)])

    def _run(prefilter: bool):
        llm = _ScriptedLLM()
        settings = Settings(_env_file=None, reconcile_contradiction_prefilter=prefilter,
                            reconcile_contradiction_max_distance=float(gold["max_distance"]))
        sp = session.begin_nested()
        plan = reconcile(session, brain.id, extraction, llm, settings=settings)
        sp.rollback()  # discard any state; we only need the plan + call count
        flagged = {i for i, c in enumerate(plan.claims) if c.contradicts_existing_id is not None}
        return llm.calls, flagged

    calls_off, flagged_off = _run(False)
    calls_on, flagged_on = _run(True)

    gold_contra = {i for i, p in enumerate(pairs) if p["is_contradiction"]}
    lost = sorted(flagged_off - flagged_on)
    false_flags = sorted(i for i in flagged_on if i not in gold_contra)
    reduction = 0.0 if calls_off == 0 else 1.0 - calls_on / calls_off
    return {
        "contradictions_off": len(flagged_off), "contradictions_on": len(flagged_on),
        "contradictions_lost": len(lost),
        "lost_detail": ", ".join(f"pair#{i}({pairs[i]['entity']})" for i in lost),
        "calls_off": calls_off, "calls_on": calls_on, "call_reduction": reduction,
        "false_flags": len(false_flags), "gold_contradictions": len(gold_contra),
        "n_pairs": len(pairs),
    }


# ── B1 driver ────────────────────────────────────────────────────────────────────────────────────
def measure_b1(session, storage, eval_dir: str) -> dict:
    """Run the B1 tamper matrix: MUST-FAIL at-rest/bundle tampers (detect 100%, correct reason) +
    MUST-VERIFY-CLEAN honest cases (0 false-alarm). Each case builds a fresh sealed chain."""
    from stoa.bundle import layout, serialize
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.events import _verify_records, verify_chain
    from stoa.models import Brain, Event, Identity
    from stoa.providers.llm import FakeLLM
    from stoa.repository import create_brain

    fx = _load_fixture_module(Path(eval_dir) / "event_tamper_fixture.py")

    def _fresh(name):
        b = create_brain(session, name=name)
        session.flush()
        return b.id

    must_fail_total = must_fail_detected = reason_mismatches = 0
    missed = []
    reason_bad = []

    # (a) at-rest tampers (edit / delete / reorder).
    for op in fx.AT_REST_TAMPERS:
        must_fail_total += 1
        bid = _fresh(f"b1-{op['name']}")
        fx.build_chain(session, bid)
        op["apply"](session, bid)
        res = verify_chain(session, bid)
        if res.ok is False:
            must_fail_detected += 1
            if res.reason not in op["expect_reasons"]:
                reason_mismatches += 1
                reason_bad.append(f"{op['name']}: got {res.reason!r}, want {op['expect_reasons']}")
        else:
            missed.append(op["name"])

    # (b) duplicate seq — only reachable via crafted records (the UNIQUE index forbids it at rest).
    must_fail_total += 1
    dup = _verify_records(fx.duplicate_seq_records())
    if dup.ok is False:
        must_fail_detected += 1
        if dup.reason != "duplicate_seq":
            reason_mismatches += 1
            reason_bad.append(f"dup-seq: got {dup.reason!r}, want 'duplicate_seq'")
    else:
        missed.append("dup-seq")

    # (c) crafted bundle: doctor seq-0's summary + recompute THAT row's hash; import must catch it.
    must_fail_total += 1
    bid = _fresh("b1-crafted-bundle")
    fx.build_chain(session, bid)
    export_full(session, storage, bid, embedding_model_id="fake-embedding")
    key = layout.graph_key(bid, "events")
    recs = serialize.load_jsonl(storage.get(key))
    storage.put(key, serialize.dump_jsonl(fx.doctor_bundle_records(recs)))
    session.delete(session.get(Brain, bid)); session.flush()
    summ = import_brain(session, storage, FakeLLM(responses=[]), bid)
    session.flush()
    if summ.history_verified is False:
        must_fail_detected += 1
    else:
        missed.append("crafted-bundle")

    # ── MUST-VERIFY-CLEAN honest cases ──
    must_clean_total = must_clean_false_alarms = 0
    false_alarm_detail = []

    # (1) clean chain verifies OK.
    must_clean_total += 1
    bid = _fresh("b1-clean")
    fx.build_chain(session, bid)
    if verify_chain(session, bid).ok is not True:
        must_clean_false_alarms += 1; false_alarm_detail.append("clean-chain")

    # (2) legacy pre-seal (seq NULL) rows must verify OK (reported as legacy, never a break).
    must_clean_total += 1
    bid = _fresh("b1-legacy")
    fx.insert_legacy_rows(session, bid, n=2)
    fx.build_chain(session, bid, n=3)
    lres = verify_chain(session, bid)
    if not (lres.ok is True and lres.legacy_count == 2):
        must_clean_false_alarms += 1; false_alarm_detail.append(f"legacy(ok={lres.ok},legacy={lres.legacy_count})")

    # (3) honest cross-instance transfer: attributed brain, export, actor+brain removed, import.
    must_clean_total += 1
    actor = Identity(subject="oidc|functional-author", email="author@functional.test")
    session.add(actor); session.flush()
    aid = actor.id
    bid = _fresh("b1-transfer")
    for i in range(4):
        from stoa.events import record_event
        record_event(session, brain_id=bid, kind="curate", summary=f"attributed {i}", actor_id=aid)
    session.flush()
    export_full(session, storage, bid, embedding_model_id="fake-embedding")
    session.delete(session.get(Brain, bid))
    session.delete(session.get(Identity, aid))
    session.flush()
    tsumm = import_brain(session, storage, FakeLLM(responses=[]), bid)
    session.flush()
    if not (tsumm.history_verified is True and verify_chain(session, bid).ok is True):
        must_clean_false_alarms += 1; false_alarm_detail.append("cross-instance-transfer")

    detection_rate = 0.0 if must_fail_total == 0 else must_fail_detected / must_fail_total
    false_alarm_rate = 0.0 if must_clean_total == 0 else must_clean_false_alarms / must_clean_total
    return {
        "detection_rate": detection_rate, "must_fail_total": must_fail_total,
        "must_fail_detected": must_fail_detected, "missed_detail": ", ".join(missed),
        "false_alarm_rate": false_alarm_rate, "must_clean_total": must_clean_total,
        "must_clean_false_alarms": must_clean_false_alarms,
        "false_alarm_detail": ", ".join(false_alarm_detail),
        "reason_mismatches": reason_mismatches, "reason_detail": "; ".join(reason_bad),
    }


# ── A driver ─────────────────────────────────────────────────────────────────────────────────────
def measure_a(eval_dir: str) -> dict:
    """Drive faithfulness.locate_quote deterministically over provenance_gold. Independent oracle for the
    span: `doc.find(quote)` (plain stdlib substring — NOT the faithfulness impl)."""
    from stoa.ingest.faithfulness import locate_quote
    from stoa.ingest.schemas import ChunkText

    root = Path(eval_dir) / "provenance_gold"
    manifest = _load_yaml(root / "manifest.yaml")
    doc_text = {d: (root / d).read_text() for d in manifest["docs"]}

    n_prov = n_fab = n_honest = 0
    span_correct = false_flags = caught = 0
    span_detail = []
    fab_detail = []
    ff_detail = []
    for c in manifest["cases"]:
        text = doc_text[c["doc"]]
        loc = locate_quote(c["quote"], [ChunkText(text=text, ordinal=0)])
        kind = c["kind"]
        if kind == "fabrication":
            n_fab += 1
            if loc.verified is False:
                caught += 1
            else:
                fab_detail.append(f"{c['doc']}: NOT caught {c['quote']!r}")
        else:  # provenance | honest_fuzzy = honest
            n_honest += 1
            if loc.verified is not True:
                false_flags += 1
                ff_detail.append(f"{c['doc']}/{kind}: {c['quote']!r}")
            if kind == "provenance":
                n_prov += 1
                idx = text.find(c["quote"])
                # span correct iff verified AND the located [start,end] overlaps the oracle occurrence.
                ok = (loc.verified and loc.start is not None
                      and loc.start < idx + len(c["quote"]) and loc.end > idx)
                if ok:
                    span_correct += 1
                else:
                    span_detail.append(f"{c['doc']}: {c['quote']!r} loc=({loc.start},{loc.end}) oracle={idx}")

    return {
        "span_accuracy": 1.0 if n_prov == 0 else span_correct / n_prov,
        "hallucination_catch": 1.0 if n_fab == 0 else caught / n_fab,
        "false_flag_rate": 0.0 if n_honest == 0 else false_flags / n_honest,
        "n_provenance": n_prov, "n_fabrication": n_fab, "n_honest": n_honest,
        "span_detail": "; ".join(span_detail), "hallucination_detail": "; ".join(fab_detail),
        "false_flag_detail": "; ".join(ff_detail),
    }


# ── C driver ─────────────────────────────────────────────────────────────────────────────────────
def _bucket_decision(dec, n_from, e_from) -> str:
    if dec.action in ("coexist", "truncate"):
        return "coexist"
    # supersede
    if n_from is None or e_from is None:
        return "degrade"
    return "supersede"


def measure_c(eval_dir: str) -> dict:
    """Drive valid_time.resolve_validity + decide + parse_temporal over valid_time_gold."""
    from stoa.ingest.valid_time import decide, parse_temporal, resolve_validity

    gold = _load_yaml(Path(eval_dir) / "valid_time_gold.yaml")

    def _resolve(side: dict):
        return resolve_validity(side.get("from"), side.get("to"))

    per_type = {}  # type -> [correct, total]
    total = correct = 0
    wrong_detail = []

    def _score(row, gold_label):
        nonlocal total, correct
        n = _resolve(row["new"]); e = _resolve(row["existing"])
        dec = decide(n, e)
        got = _bucket_decision(dec, n[0], e[0])
        t = row.get("type", "?")
        pt = per_type.setdefault(t, [0, 0]); pt[1] += 1; total += 1
        if got == gold_label:
            correct += 1; pt[0] += 1
        else:
            wrong_detail.append(f"{row.get('id','?')}({t}): got {got}, want {gold_label}")
        return dec, n, e

    for row in gold.get("decisions", []):
        _score(row, row["gold"])

    # degrade subset: gold is 'degrade' AND the parity guard (supersede + conflict False, byte-identical).
    degrade_pass = degrade_total = 0
    degrade_detail = []
    for row in gold.get("degrade", []):
        dec, n, e = _score(row, "degrade")
        degrade_total += 1
        if dec.action == "supersede" and dec.conflict is False:
            degrade_pass += 1
        else:
            degrade_detail.append(f"{row.get('id','?')}: action={dec.action} conflict={dec.conflict}")

    # fabrication guard: relative/vague strings must parse to (None, None).
    fabricated = 0
    fab_detail = []
    for s in gold.get("relative_strings", []):
        dt, prec = parse_temporal(s)
        if dt is not None:
            fabricated += 1
            fab_detail.append(f"{s!r}->{dt.isoformat()}")

    # explicit-date control: real ISO dates MUST parse with the derived precision.
    explicit_fail = 0
    explicit_detail = []
    for row in gold.get("explicit_dates", []):
        dt, prec = parse_temporal(row["raw"])
        if dt is None or prec != row["precision"]:
            explicit_fail += 1
            explicit_detail.append(f"{row['raw']!r}->({dt},{prec}) want {row['precision']}")

    per_type_acc = {t: (c / n if n else 1.0) for t, (c, n) in per_type.items()}
    return {
        "decision_accuracy": 1.0 if total == 0 else correct / total,
        "min_per_type_accuracy": min(per_type_acc.values()) if per_type_acc else 1.0,
        "per_type": {t: round(a, 3) for t, a in per_type_acc.items()},
        "decision_detail": "; ".join(wrong_detail),
        "degrade_parity": 1.0 if degrade_total == 0 else degrade_pass / degrade_total,
        "degrade_detail": "; ".join(degrade_detail),
        "fabricated_dates": fabricated, "fabricated_detail": "; ".join(fab_detail),
        "explicit_parse_failures": explicit_fail, "explicit_detail": "; ".join(explicit_detail),
        "n_decisions": total,
    }


# ── orchestrator ───────────────────────────────────────────────────────────────────────────────────
def _f_run_eval() -> list[str]:
    return [RUN_EVAL_CELLS[1], RUN_EVAL_CELLS[2]]


def run_functional_gate(*, session, storage, eval_dir: str) -> list[FunctionalGateResult]:
    """Run the whole DETERMINISTIC tier and return per-feature FunctionalGateResults. A measurement that
    raises is turned into a FAIL result carrying the exception (never a silent skip)."""
    specs = [
        ("F", "F canonicalization (vocab_gold)", lambda: measure_f(session, eval_dir), f_gate, _f_run_eval()),
        ("G2", "G2 contradiction pre-filter parity (contradiction_pairs)",
         lambda: measure_g2(session, eval_dir), g2_gate, [RUN_EVAL_CELLS[5]]),
        ("B1", "B1 tamper/deletion-evident seal (event_tamper_fixture)",
         lambda: measure_b1(session, storage, eval_dir), b1_gate, []),
        ("A", "A source-span + faithfulness (provenance_gold)", lambda: measure_a(eval_dir), a_gate,
         [RUN_EVAL_CELLS[3]]),
        ("C", "C bitemporal-lite valid-time (valid_time_gold)", lambda: measure_c(eval_dir), c_gate,
         [RUN_EVAL_CELLS[4]]),
    ]
    results: list[FunctionalGateResult] = []
    for feature, title, measure, gate, cells in specs:
        try:
            metrics = measure()
            results.append(FunctionalGateResult(feature, title, gate(metrics), metrics, cells))
        except Exception as exc:  # a driver crash is a gate FAILURE, surfaced loudly
            results.append(FunctionalGateResult(
                feature, title, GateResult(passed=False, violations=[f"measurement raised: {exc!r}"]),
                {"error": repr(exc)}, cells))
    return results


# The per-feature PASS/FAIL readout lives in report.py (mirroring render_markdown). Re-exported here for
# ergonomics; report.py does NOT import functional, so this one-directional import can't create a cycle.
from stoa.eval.report import render_functional_gate  # noqa: E402,F401
