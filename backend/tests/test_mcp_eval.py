"""Fingerprint-gated, full-corpus MCP eval — proves real gold questions are solved THROUGH the
MCP tools with a real LLM, but self-skips when nothing that could change the tools' answers moved.

TWO layers live here:

  1. The GATE unit tests (always run — no DB/LLM). They prove the self-skip is trustworthy:
     the fingerprint composes ingest + mcp-code + retrieval-code correctly, moves when any of those
     move, and the result manifest skips on a recorded PASS / runs otherwise (self-healing on a
     corrupt/missing manifest). This is the user's actual ask — the gate must provably work — so
     it's tested hard and runs in every environment.

  2. The RUN_EVAL-gated full-corpus eval (`test_mcp_full_corpus_eval_through_tools`). It ingests the
     full corpus_multihop/ set once (reusing the fingerprinted brain cache, so the ~25-min ingest is
     itself skipped on a warm brain hit — orthogonal to the result gate) and answers every gold query
     THROUGH `stoa.mcp.tools.ask_tool` (the MCP tool: auth adapter → resolve_brain → ask_tool →
     answer), then judges against gold and asserts the absolute-quality floors. On PASS it records
     fingerprint→PASS so the next unchanged run self-skips.

WHAT THE REAL EVAL PROVES + WHEN IT RE-RUNS
-------------------------------------------
It proves the *tools*, not just the pipeline, solve real multi-hop questions end to end with a real
model — the direct-`answer()` eval (test_eval_smoke.py / the CLI harness) can't, because it never
crosses the tool boundary (identity resolution, brain addressing, citation shaping). It re-runs ONLY
when the MCP-eval fingerprint moves — i.e. when the corpus, the ingestion code/model identity, the
MCP tool surface (stoa/mcp/**.py), or the retrieval code (stoa/retrieval/**.py) changes. It does NOT
re-run for docs, unrelated frontend, or an unrelated subsystem. A skip prints WHY (unchanged since
<digest>); a run prints WHICH component moved (diff_components). This mirrors the touch-what-it-tests
re-run cadence.

HOW TO RUN IT (real-loop / handoff check — NOT the default suite; needs real Bedrock + Postgres):

    export STOA_LLM_PROVIDER=bedrock STOA_AWS_REGION=us-west-2 AWS_PROFILE=default RUN_EVAL=1
    uv run alembic upgrade head            # once, against the validated Docker `db`
    uv run pytest tests/test_mcp_eval.py -k full_corpus -v -s

Cost: this is the full-corpus real-Bedrock run (~25-30 min on a COLD ingest; fast on a warm
brain-cache hit + then a per-query answer/judge loop). It is NOT capped — it fires only when the
fingerprint moves. The unit gate below is what guarantees it fires only then.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

import stoa.eval.mcp_fingerprint as mfp
from stoa.eval.mcp_fingerprint import (compute_mcp_eval_fingerprint, record_result,
                                       should_skip, all_results)
from stoa.eval.fingerprint import diff_components

pytestmark_eval = pytest.mark.eval   # applied to the real-run test only, not the unit gate

_EVAL_ROOT = Path(__file__).resolve().parent.parent / "eval"
_MULTIHOP_CORPUS = str(_EVAL_ROOT / "corpus_multihop")
_MULTIHOP_QUERIES = str(_EVAL_ROOT / "queries_multihop.yaml")


# --------------------------------------------------------------------------------------------------
# GATE UNIT TESTS — always run (no DB/LLM). These are the guard that the self-skip is trustworthy.
# --------------------------------------------------------------------------------------------------

def _fp(corpus_dir, **over):
    kw = dict(llm_provider="bedrock", describe_model_id="haiku", extract_model_id="opus",
              reconcile_model_id="opus", embed_model_id="titan", chat_model_id="opus",
              chunk_target_tokens=512, chunk_overlap_tokens=64,
              retrieval_settings={"retrieval_seed_k": 8, "retrieval_ppr": True,
                                  "retrieval_hybrid": True, "retrieval_gate": True})
    kw.update(over)
    return compute_mcp_eval_fingerprint(corpus_dir, **kw)


def _corpus(tmp_path, files: dict[str, str]):
    d = tmp_path / "corpus"; d.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (d / name).write_text(body)
    return str(d)


# Exactly the retrieval-time Settings fields `retrieve()` + the gate/PPR/walk it calls consume
# (verified against pipeline.py / gate.py / walk.py — see the mcp_fingerprint module docstring).
# Each is STOA_-env-overridable and changes which chunks/graph nodes reach synthesis → a different
# answer, so all must be in the fingerprint. Kept as an explicit list so the set is auditable and a
# newly-consumed knob is a one-line add (not a silent gap). The reranker is per-BRAIN (not a
# retrieve-time Settings read) → covered by the brain identity, so it's deliberately absent.
_RETRIEVAL_FP_FIELDS = (
    "retrieval_seed_k", "retrieval_candidate_k", "retrieval_hybrid",
    "retrieval_gate", "gate_agreement_topk", "gate_agreement_min",
    "retrieval_ppr", "retrieval_graph_depth", "ppr_max_nodes", "context_budget_tokens",
)


def _retrieval_fp_settings(settings) -> dict:
    """Pull the retrieval-time knobs (the fields `retrieve()` reads) off a Settings into the dict
    `compute_mcp_eval_fingerprint(retrieval_settings=...)` folds in. Pure; no DB/LLM."""
    return {f: getattr(settings, f) for f in _RETRIEVAL_FP_FIELDS}


def test_mcp_fingerprint_is_stable_for_identical_inputs(tmp_path):
    c = _corpus(tmp_path, {"a.md": "alpha", "b.md": "beta"})
    assert _fp(c).digest == _fp(c).digest
    assert isinstance(_fp(c).digest, str) and len(_fp(c).digest) == 64  # sha256 hex


def test_mcp_fingerprint_folds_in_all_answer_affecting_layers(tmp_path):
    """The composite carries the ingest components PLUS mcp_code, retrieval_code, chat_model_id, and
    one `retrieval:<field>` entry per retrieval knob — every layer a tool's answer depends on.
    Guards against dropping a layer (which would make the eval blind to that kind of change, i.e. a
    false SKIP of a real regression)."""
    comp = _fp(_corpus(tmp_path, {"a.md": "alpha"})).components
    # ingest components are present (a representative subset — the ingest fingerprint owns the full set)
    assert {"corpus", "ingest_code", "extract_model_id", "embed_model_id"} <= set(comp)
    # ...and the MCP-eval-specific layers are folded in
    assert "mcp_code" in comp and "retrieval_code" in comp
    assert len(comp["mcp_code"]) == 64 and len(comp["retrieval_code"]) == 64  # real sha256 hashes
    assert comp["chat_model_id"] == "opus"                                    # synthesis model in scope
    # the retrieval-time knobs are namespaced under retrieval:<field>
    assert comp["retrieval:retrieval_seed_k"] == 8
    assert comp["retrieval:retrieval_ppr"] is True


def test_mcp_fingerprint_moves_when_ingest_component_moves(tmp_path):
    """A change to any ingest input (here: the EXTRACT model — the key graph-shaping tier) must move
    the composite MCP-eval digest, since the corpus/ingestion is part of it."""
    c = _corpus(tmp_path, {"a.md": "alpha"})
    assert _fp(c, extract_model_id="opus").digest != _fp(c, extract_model_id="sonnet").digest
    assert _fp(c, embed_model_id="titan").digest != _fp(c, embed_model_id="bge-m3").digest
    # a corpus edit moves it too (delegated to compute_ingest_fingerprint's corpus hash)
    before = _fp(c).digest
    (tmp_path / "corpus" / "a.md").write_text("ALPHA-CHANGED")
    assert _fp(c).digest != before


def test_mcp_fingerprint_moves_when_chat_model_changes(tmp_path):
    """Closes false-skip gap #1: `answer()` synthesizes the answer TEXT via Task.CHAT, so swapping
    STOA_MODEL_CHAT changes the answer while EXTRACT/RECONCILE stay put. The digest MUST move, and
    diff_components must name `chat_model_id` — else a stale PASS would false-skip a real answer change."""
    c = _corpus(tmp_path, {"a.md": "alpha"})
    a = _fp(c, chat_model_id="opus")
    b = _fp(c, chat_model_id="sonnet")
    assert a.digest != b.digest
    assert diff_components(a.components, b.components) == ["chat_model_id"]


def test_mcp_fingerprint_moves_when_a_retrieval_setting_changes(tmp_path):
    """Closes false-skip gap #2: the retrieval-time knobs `retrieve()` reads (seed_k, ppr, gate, …)
    are env-overridable and change which chunks/nodes reach synthesis → a different answer with the
    code unchanged. Each must move the digest, and diff_components must name the exact knob."""
    c = _corpus(tmp_path, {"a.md": "alpha"})
    base = {"retrieval_seed_k": 8, "retrieval_ppr": True, "retrieval_hybrid": True}
    # toggling PPR moves it and names retrieval:retrieval_ppr
    ppr_on = _fp(c, retrieval_settings={**base, "retrieval_ppr": True})
    ppr_off = _fp(c, retrieval_settings={**base, "retrieval_ppr": False})
    assert ppr_on.digest != ppr_off.digest
    assert diff_components(ppr_on.components, ppr_off.components) == ["retrieval:retrieval_ppr"]
    # a different seed_k moves it and names retrieval:retrieval_seed_k
    k8 = _fp(c, retrieval_settings={**base, "retrieval_seed_k": 8})
    k5 = _fp(c, retrieval_settings={**base, "retrieval_seed_k": 5})
    assert k8.digest != k5.digest
    assert diff_components(k8.components, k5.components) == ["retrieval:retrieval_seed_k"]


def test_retrieval_fp_settings_pulls_the_fields_retrieve_reads():
    """The call-site helper must pull exactly the retrieval-time fields off a real Settings — and
    those must be attributes that exist (a typo'd field name would silently drop a knob from the
    fingerprint → a false-skip gap). Guards the list against Settings drift."""
    from stoa.config import Settings
    got = _retrieval_fp_settings(Settings())
    assert set(got) == set(_RETRIEVAL_FP_FIELDS)
    # every field resolved to a real Settings value (not a missing-attr default) — proves no typo
    for f in _RETRIEVAL_FP_FIELDS:
        assert got[f] == getattr(Settings(), f)


def test_mcp_fingerprint_moves_when_mcp_tool_surface_changes(tmp_path, monkeypatch):
    """Editing a byte under stoa/mcp/ must move the digest — a tool-code change can alter what the
    caller sees, so the eval must re-run. Simulated by pointing the tree-hasher at a tmp dir we edit
    (proves the mechanism without editing the real package)."""
    c = _corpus(tmp_path, {"a.md": "alpha"})
    mcp_tree = tmp_path / "mcp"; mcp_tree.mkdir()
    (mcp_tree / "tools.py").write_text("def ask_tool(): ...\n")
    monkeypatch.setattr(mfp, "_MCP_DIR", mcp_tree)
    before = _fp(c).digest
    assert diff_components(_fp(c).components, _fp(c).components) == []   # stable before the edit
    (mcp_tree / "tools.py").write_text("def ask_tool(): return 'CHANGED'\n")
    after = _fp(c)
    assert after.digest != before
    # ...and diff_components names the moved layer (never a silent re-run)
    prior = dict(after.components); prior["mcp_code"] = "0" * 64
    assert "mcp_code" in diff_components(after.components, prior)


def test_mcp_fingerprint_moves_when_retrieval_code_changes(tmp_path, monkeypatch):
    """Editing a byte under stoa/retrieval/ must move the digest — stoa_ask wraps answer(), so a
    retrieval change alters the answers even with an identical graph."""
    c = _corpus(tmp_path, {"a.md": "alpha"})
    ret_tree = tmp_path / "retrieval"; ret_tree.mkdir()
    (ret_tree / "pipeline.py").write_text("def retrieve(): ...\n")
    monkeypatch.setattr(mfp, "_RETRIEVAL_DIR", ret_tree)
    before = _fp(c).digest
    (ret_tree / "pipeline.py").write_text("def retrieve(): return 'CHANGED'\n")
    assert _fp(c).digest != before


def test_mcp_fingerprint_unchanged_when_unrelated_file_edited(tmp_path, monkeypatch):
    """The negative case — the user's whole point: an edit OUTSIDE the tracked trees (corpus /
    ingest / mcp / retrieval) must NOT move the digest, so an unrelated change does not trigger the
    25-min re-run. Simulated by editing a file in a dir the fingerprint doesn't hash."""
    c = _corpus(tmp_path, {"a.md": "alpha"})
    mcp_tree = tmp_path / "mcp"; mcp_tree.mkdir()
    (mcp_tree / "tools.py").write_text("def ask_tool(): ...\n")
    ret_tree = tmp_path / "retrieval"; ret_tree.mkdir()
    (ret_tree / "pipeline.py").write_text("def retrieve(): ...\n")
    monkeypatch.setattr(mfp, "_MCP_DIR", mcp_tree)
    monkeypatch.setattr(mfp, "_RETRIEVAL_DIR", ret_tree)
    before = _fp(c).digest
    # edit an unrelated file that lives in none of the four hashed trees
    (tmp_path / "unrelated_readme.md").write_text("this is documentation, not a tracked input")
    (tmp_path / "corpus" / "notes.log").write_text("not a supported corpus extension")
    assert _fp(c).digest == before


def test_hash_py_tree_is_order_independent_and_content_exact(tmp_path):
    """The tree hasher hashes path+bytes sorted by rel-path: same files → same hash regardless of
    creation order; a content edit changes it; a missing dir is the stable empty digest (never
    raises)."""
    a = tmp_path / "a"; a.mkdir()
    (a / "z.py").write_text("z"); (a / "a.py").write_text("a")
    b = tmp_path / "b"; b.mkdir()
    (b / "a.py").write_text("a"); (b / "z.py").write_text("z")   # created in a different order
    assert mfp._hash_py_tree(a) == mfp._hash_py_tree(b)
    (b / "a.py").write_text("a-CHANGED")
    assert mfp._hash_py_tree(a) != mfp._hash_py_tree(b)
    # a missing dir is a stable digest, not a crash
    missing = mfp._hash_py_tree(tmp_path / "does-not-exist")
    assert isinstance(missing, str) and len(missing) == 64


# --- the result-manifest gate (skip-on-PASS, run-otherwise, self-healing) -------------------------

def test_gate_skips_only_on_recorded_pass(tmp_path):
    cache = str(tmp_path / ".eval_cache")
    fp = _fp(_corpus(tmp_path, {"a.md": "alpha"}))
    assert should_skip(cache, fp.digest) is False          # no record yet → run
    record_result(cache, fp.digest, result="PASS", components=fp.components)
    assert should_skip(cache, fp.digest) is True           # recorded PASS → skip
    # ...and the recorded components round-trip so diff_components can name a later miss
    assert all_results(cache)[fp.digest]["components"] == fp.components


def test_gate_runs_for_a_different_fingerprint(tmp_path):
    cache = str(tmp_path / ".eval_cache")
    x = _fp(_corpus(tmp_path, {"a.md": "alpha"}))
    y = _fp(_corpus(tmp_path / "y", {"a.md": "DIFFERENT"}))
    assert x.digest != y.digest
    record_result(cache, x.digest, result="PASS", components=x.components)
    assert should_skip(cache, x.digest) is True            # the recorded one skips
    assert should_skip(cache, y.digest) is False           # a moved fingerprint runs


def test_gate_runs_on_recorded_fail(tmp_path):
    """A recorded FAIL must NOT skip — never skip into a known-failing state; re-run to re-check."""
    cache = str(tmp_path / ".eval_cache")
    fp = _fp(_corpus(tmp_path, {"a.md": "alpha"}))
    record_result(cache, fp.digest, result="FAIL", components=fp.components)
    assert should_skip(cache, fp.digest) is False


def test_gate_is_self_healing_on_missing_or_corrupt_manifest(tmp_path):
    """Missing manifest → run (no record). Corrupt manifest → run (treated as no record, never a
    crash) — mirrors persist.py / the judge cache."""
    cache = tmp_path / ".eval_cache"
    fp = _fp(_corpus(tmp_path, {"a.md": "alpha"}))
    assert should_skip(str(cache), fp.digest) is False     # missing dir/file
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "mcp_eval.json").write_text("{ this is not valid json ]")
    assert should_skip(str(cache), fp.digest) is False     # corrupt → run, not crash
    assert all_results(str(cache)) == {}                   # corrupt read is an empty manifest


def test_record_result_write_is_atomic_and_reloadable(tmp_path):
    """A recorded result reloads across a fresh read (atomic temp+replace, like persist._write)."""
    cache = str(tmp_path / ".eval_cache")
    fp = _fp(_corpus(tmp_path, {"a.md": "alpha"}))
    record_result(cache, fp.digest, result="PASS", components=fp.components,
                  summary={"context_recall@k": 0.91})
    reloaded = all_results(cache)
    assert reloaded[fp.digest]["result"] == "PASS"
    assert reloaded[fp.digest]["summary"]["context_recall@k"] == 0.91


# --------------------------------------------------------------------------------------------------
# THE REAL EVAL — RUN_EVAL-gated, real Bedrock + Postgres. Answers gold queries THROUGH ask_tool.
# --------------------------------------------------------------------------------------------------

# The absolute-quality floors we assert the tool answers clear (a documented subset of the retrieval exit
# gate — the through-the-tools eval mirrors the same bar). The judge floor (faithfulness/coverage)
# is the two-tier catastrophic floor; context-recall floor proves the gold source reaches the
# assembled context via the tool path. Kept explicit here so the MCP bar is findable.
_MCP_JUDGE_FLOOR = 0.80          # matches _M1_JUDGE_FLOOR (cli.py)
_MCP_CONTEXT_RECALL_FLOOR = 0.70  # matches the multi_hop context_recall@k slice floor (cli.py)


@pytestmark_eval
def test_mcp_full_corpus_eval_through_tools(require_eval):
    """Full corpus_multihop/ eval routed THROUGH stoa_ask (the MCP tool), fingerprint-gated.

    Self-skips when the MCP-eval fingerprint (tool surface + retrieval + corpus/ingestion) is
    unchanged since a recorded PASS. Otherwise ingests the corpus (reusing the fingerprinted brain
    cache — the 25-min ingest itself is skipped on a warm brain hit), answers every gold query via
    `ask_tool`, judges against gold, and asserts the absolute floors. On PASS, records fingerprint→PASS so
    the next unchanged run skips. See the module docstring for what it proves + when it re-runs."""
    from stoa.config import Settings
    from stoa.db import make_session_factory, session_scope
    from stoa.eval.corpus import CorpusResult, ingest_corpus, teardown_brain
    from stoa.eval.fixtures import load_eval_set
    from stoa.eval.judge import Judge
    from stoa.eval.metrics import recall_at_k
    from stoa.eval.persist import lookup_brain, record_brain
    from stoa.eval.run import _looks_like_decline
    from stoa.mcp import tools
    from stoa.auth.identity import resolve_none
    from stoa.models import Source
    from stoa.providers.llm import get_llm
    from stoa.providers.models import Task, default_embedder
    from stoa.retrieval.pipeline import retrieve

    settings = Settings()
    llm = get_llm(settings)
    eval_set = load_eval_set(_MULTIHOP_QUERIES)
    cache_dir = str(Path(_MULTIHOP_QUERIES).resolve().parent / ".eval_cache")

    # 1) Compute the MCP-eval fingerprint over the SAME ingest identity the CLI harness uses (the
    #    DESCRIBE/EXTRACT/RECONCILE tiers build the graph; embedder from default_embedder) PLUS the
    #    mcp + retrieval code hashes, the CHAT (synthesis) model id, and the retrieval-time Settings
    #    VALUES `retrieve()` reads. This is the self-skip gate. `_retrieval_fp_settings(settings)`
    #    below names exactly the fields the retrieval path consumes (verified against the code).
    embed_model, _ = default_embedder(settings)
    fp = compute_mcp_eval_fingerprint(
        _MULTIHOP_CORPUS, llm_provider=settings.llm_provider,
        describe_model_id=llm.for_task(Task.DESCRIBE).inference_model_id,
        extract_model_id=llm.for_task(Task.EXTRACT).inference_model_id,
        reconcile_model_id=llm.for_task(Task.RECONCILE).inference_model_id,
        embed_model_id=embed_model,
        chat_model_id=llm.for_task(Task.CHAT).inference_model_id,
        chunk_target_tokens=settings.chunk_target_tokens,
        chunk_overlap_tokens=settings.chunk_overlap_tokens,
        contextual_enabled=settings.contextual_retrieval,
        content_aware_extraction=settings.content_aware_extraction,
        retrieval_settings=_retrieval_fp_settings(settings))

    if should_skip(cache_dir, fp.digest):
        pytest.skip(f"MCP eval skipped: tool surface + retrieval + corpus unchanged since "
                    f"{fp.digest[:12]} (last: PASS).")

    # honest run: name WHICH layer moved vs the (single) prior record, if any — never a silent re-run
    prior = all_results(cache_dir)
    if len(prior) == 1:
        moved = diff_components(fp.components, next(iter(prior.values())).get("components", {}))
        print(f"MCP eval RUNNING — moved: {', '.join(moved) or 'unknown'} (fp {fp.digest[:12]})")
    else:
        print(f"MCP eval RUNNING — no single prior to diff (fp {fp.digest[:12]}); "
              f"full-corpus real-Bedrock run (~25-30 min cold ingest, fast on a warm brain cache).")

    factory = make_session_factory(settings)
    judge = Judge(llm=llm.for_task(Task.CHAT), cache_dir=cache_dir)

    with session_scope(factory) as s:
        # 2) Ingest OR reuse the fingerprinted brain (orthogonal reuse: skips the 25-min ingest on a
        #    warm brain hit). We keep the brain (record it) so subsequent runs reuse it.
        bid = lookup_brain(s, cache_dir, fp.digest)
        if bid is not None:
            print(f"reusing eval brain {bid} (fingerprint match) — ingest skipped")
            corpus = CorpusResult(brain_id=bid)
            for src in s.query(Source).filter_by(brain_id=bid).all():
                corpus.source_id_by_label[src.title] = str(src.id)
            reused = True
        else:
            corpus = ingest_corpus(session=s, settings=settings, llm=llm,
                                   corpus_dir=_MULTIHOP_CORPUS)
            s.flush()
            record_brain(cache_dir, fp.digest, corpus.brain_id, fp.components)
            reused = False

        assert not corpus.skipped, f"corpus docs failed to ingest (invalid run): {corpus.skipped}"

        # 3) Answer each gold query THROUGH ask_tool (the tool path: resolve_none → resolve_brain →
        #    ask_tool → answer) — this is the point, proving the TOOLS solve real questions. We judge
        #    against gold using the same Judge + gold-source assertions the direct eval uses.
        title_by_id = {v: k for k, v in corpus.source_id_by_label.items()}
        context_recalls: list[float] = []
        faithfulness_scores: list[float] = []
        coverage_scores: list[float] = []
        cite_failures: list[str] = []
        decline_failures: list[str] = []

        for q in eval_set.queries:
            # a per-query SAVEPOINT mirrors run.py: one query's failure must not sink the run/teardown
            sp = s.begin_nested()
            try:
                res = tools.ask_tool(session=s, settings=settings, llm=llm, ident=resolve_none(),
                                     question=q.question, brain=corpus.brain_id, request=None)
                # gold-source citation check: an answerable must_cite query must cite (through the tool)
                if q.must_cite and not q.no_answer_expected and not res.citations:
                    cite_failures.append(q.id)
                # correct-decline check for no-answer queries
                if q.no_answer_expected and not _looks_like_decline(res.answer):
                    decline_failures.append(q.id)

                # context-recall over the SAME retrieval the tool answered from (a second retrieve
                # is cheap vs the answer synthesis and gives us the gold-in-context signal the tool
                # surface doesn't expose; this is measurement, not a second answer).
                if not q.no_answer_expected:
                    r = retrieve(session=s, settings=settings, llm=llm,
                                 brain_ids=[corpus.brain_id], question=q.question)
                    ctx = r.trace.context_source_ids if r.trace else []
                    gold = {corpus.source_id_by_label[l] for l in q.relevant_source_ids
                            if l in corpus.source_id_by_label}
                    context_recalls.append(recall_at_k(ctx, gold, eval_set.seed_k))
                    # judge the TOOL's answer against gold (faithfulness on the answered context;
                    # coverage on the expected points)
                    faithfulness_scores.append(
                        judge.faithfulness(answer=res.answer, context=r.context.text).score)
                    if q.expected_answer_points:
                        coverage_scores.append(judge.answer_coverage(
                            question=q.question, answer=res.answer,
                            expected_points=q.expected_answer_points).score)
                sp.commit()
            except Exception as exc:   # one query's failure must not sink the arm
                sp.rollback()
                raise AssertionError(f"query {q.id} errored through the MCP tool: {exc!r}") from exc

        if not reused:
            teardown_brain(s, corpus.brain_id)  # only tear down a brain we built here and did NOT cache
            s.flush()

    # 4) Assert the absolute floors on the TOOL answers, then record the outcome for the gate.
    def _mean(xs):
        vals = [x for x in xs if not (isinstance(x, float) and math.isnan(x))]
        return sum(vals) / len(vals) if vals else math.nan

    mean_ctx = _mean(context_recalls)
    mean_faith = _mean(faithfulness_scores)
    mean_cov = _mean(coverage_scores)
    summary = {"context_recall@k": mean_ctx, "faithfulness": mean_faith, "coverage": mean_cov,
               "cite_failures": cite_failures, "decline_failures": decline_failures,
               "n_queries": len(eval_set.queries)}
    print(f"MCP eval result: {summary}")

    violations: list[str] = []
    if cite_failures:
        violations.append(f"must_cite failed through the tool for: {cite_failures}")
    if decline_failures:
        violations.append(f"no-answer queries did not decline through the tool: {decline_failures}")
    if not math.isnan(mean_ctx) and mean_ctx < _MCP_CONTEXT_RECALL_FLOOR:
        violations.append(f"context_recall@k {mean_ctx:.3f} < floor {_MCP_CONTEXT_RECALL_FLOOR}")
    if not math.isnan(mean_faith) and mean_faith < _MCP_JUDGE_FLOOR:
        violations.append(f"faithfulness {mean_faith:.3f} < floor {_MCP_JUDGE_FLOOR}")
    if not math.isnan(mean_cov) and mean_cov < _MCP_JUDGE_FLOOR:
        violations.append(f"coverage {mean_cov:.3f} < floor {_MCP_JUDGE_FLOOR}")

    # record the outcome BEFORE asserting, so a PASS is cached (→ next unchanged run skips) and a
    # FAIL is recorded as FAIL (→ never skips into a known-failing state).
    record_result(cache_dir, fp.digest, result=("FAIL" if violations else "PASS"),
                  components=fp.components, summary=summary)
    assert not violations, "MCP eval floors not met through the tools:\n" + "\n".join(violations)
