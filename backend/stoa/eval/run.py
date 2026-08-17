"""Run one retrieval config over an eval set and produce a RunReport.

Flow: ingest the corpus into a throwaway brain → for each query run ONE real retrieve()
(scoped under a per-query SAVEPOINT) → synthesize the answer from THAT retrieval (so the
judged context == the answer's context) and take citations from the same retrieval →
compute metrics → aggregate (overall + per content type). The judge is optional (None skips
answer-quality metrics, e.g. in wiring tests).

Resiliency: a single query's failure (provider 429/timeout, DB hiccup) is isolated by a
savepoint — it rolls back only that query (the ingested corpus survives), records an all-NaN
QueryRow with `error` set, and the loop continues so the rest of the run still scores."""
from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.eval.corpus import ingest_corpus, teardown_brain
from stoa.eval.fixtures import EvalSet, EvalQuery
from stoa.eval.judge import Judge
from stoa.eval.metrics import (hit_at_n, mrr, ndcg_at_k, recall_at_k,
                               all_recall_at_k, passage_recall_at_k, all_passage_recall_at_k)
from stoa.eval.usage import usage_capture
from stoa.providers.llm import LLMProvider
from stoa.retrieval.pipeline import _chat_scoped_llm, retrieve, synthesize_stream
from stoa.tokens import count_tokens


@dataclass
class QueryRow:
    query_id: str
    content_type: str
    seed_recall: float = math.nan
    context_recall: float = math.nan
    ndcg: float = math.nan
    mrr_score: float = math.nan
    named_thing_hit1: float = math.nan
    named_thing_hit3: float = math.nan
    cited: bool = False
    # whether a citation is REQUIRED for this query (q.must_cite and not no_answer_expected);
    # must_cite_pass averages `cited` only over rows where this holds, so a correctly-declining
    # no-answer row (rightly uncited) is not scored as a citation failure.
    must_cite_applies: bool = False
    declined_correctly: float = math.nan   # for no_answer_expected queries
    faithfulness: float = math.nan
    coverage: float = math.nan
    # the label-free regression signal: the ranked seed source ids actually retrieved
    seed_source_ids: list[str] = field(default_factory=list)
    # stable per-query seed identity for the label-free regression gate: SOURCE TITLES (corpus
    # filenames), NOT per-ingest UUIDs — so a re-ingest with equivalent retrieval still matches
    # the baseline. Resolved from source_id_by_label (inverted) at scoring time.
    seed_source_titles: list[str] = field(default_factory=list)
    all_recall: float = math.nan          # source-level All-Recall@k (multi-hop completeness)
    passage_recall: float = math.nan      # fraction of gold quotes found in retrieved chunks
    all_passage_recall: float = math.nan  # every gold quote found (multi-hop)
    # G1's DIRECT proof (bridged queries only; NaN otherwise → excluded from the mean): did the
    # query's gold synonym-referenced node get SEEDED into the PPR walk? 1.0 if the canonical node is
    # in trace.seed_node_ids, else 0.0. Non-saturating — it measures the exact step G1 changes, so
    # the win shows even when the source-level walk recovers the doc anyway. REPORTED, not gated.
    node_seed_recall: float = math.nan
    multi_hop: bool = False   # mirrors EvalQuery.multi_hop, so the report can slice the hard set
    # set when this query failed to score (provider/DB error); its metrics stay all-NaN and the
    # run still completes. repr(exc) so the failure travels with the report.
    error: str | None = None
    # cost/latency instrumentation (eval-only). LLM-call/input-token counts come from the
    # usage meter (real provider only); output tokens are counted from the produced answer text
    # so they're populated even under FakeLLM. wall_ms is reported, never gated (noisy).
    query_llm_calls: int = 0
    query_input_tokens: int = 0
    query_output_tokens: int = 0
    query_wall_ms: float = 0.0
    answer_relevancy: float = math.nan   # reported, not gated this cycle

    def passed(self) -> bool:
        """A query 'passes' (for paired A/B) when its primary guardrail holds: for a normal
        query, the gold source reached the context; for a no-answer query, it declined."""
        if not math.isnan(self.declined_correctly):
            return self.declined_correctly == 1.0
        return (not math.isnan(self.context_recall)) and self.context_recall > 0.0


@dataclass
class RunReport:
    config_label: str = ""
    rows: list[QueryRow] = field(default_factory=list)
    by_content_type: dict[str, list[QueryRow]] = field(default_factory=dict)
    by_multi_hop: dict[str, list["QueryRow"]] = field(default_factory=dict)
    # corpus docs whose ingest failed and were skipped (from CorpusResult.skipped). Surfaced so
    # the skip isn't silent in CI / --save-baseline / compare: an A/B compare is invalid if skips
    # differ between runs, and a non-empty list here flags incomplete results.
    skipped_corpus_docs: list[str] = field(default_factory=list)
    doc_usage: dict = field(default_factory=dict)   # filename -> UsageTotals; set from CorpusResult

    def aggregate(self) -> dict[str, float]:
        return {
            "seed_recall@k": _mean(r.seed_recall for r in self.rows),
            "context_recall@k": _mean(r.context_recall for r in self.rows),
            "ndcg@k": _mean(r.ndcg for r in self.rows),
            "mrr": _mean(r.mrr_score for r in self.rows),
            "named_thing_hit@1": _mean(r.named_thing_hit1 for r in self.rows),
            "named_thing_hit@3": _mean(r.named_thing_hit3 for r in self.rows),
            # only rows that actually require a citation; NaN (skip) when none do — never a hard 0.0
            "must_cite_pass": _mean(1.0 if r.cited else 0.0
                                    for r in self.rows if r.must_cite_applies),
            # avg over no-answer rows only (normal-query NaN rows skipped by _mean); 1.0 = all declined
            "decline_rate": _mean(r.declined_correctly for r in self.rows),
            "faithfulness": _mean(r.faithfulness for r in self.rows),
            "coverage": _mean(r.coverage for r in self.rows),
            "all_recall@k": _mean(r.all_recall for r in self.rows),
            "passage_recall@k": _mean(r.passage_recall for r in self.rows),
            "all_passage_recall@k": _mean(r.all_passage_recall for r in self.rows),
            # G1 node-level proof — averaged ONLY over queries with a bridge that resolved a gold
            # node (NaN rows skipped by _mean); the *_n key reports that denominator so a small
            # bridged subset can't be mistaken for the whole set. Reported, never gated (young metric).
            "node_seed_recall": _mean(r.node_seed_recall for r in self.rows),
            "node_seed_recall_n": float(sum(
                1 for r in self.rows
                if not (isinstance(r.node_seed_recall, float) and math.isnan(r.node_seed_recall)))),
            "answer_relevancy": _mean(r.answer_relevancy for r in self.rows),
            "query_llm_calls": _mean(float(r.query_llm_calls) for r in self.rows),
            "query_input_tokens": _mean(float(r.query_input_tokens) for r in self.rows),
            "query_output_tokens": _mean(float(r.query_output_tokens) for r in self.rows),
            "query_wall_ms": _mean(r.query_wall_ms for r in self.rows),
        }


def _mean(xs) -> float:
    vals = [x for x in xs if not (isinstance(x, float) and math.isnan(x))]
    return sum(vals) / len(vals) if vals else math.nan


def run_eval(*, session: Session, settings: Settings, llm: LLMProvider, judge: Judge | None,
             eval_set: EvalSet, corpus_dir: str, config_label: str = "",
             keep_brain: bool = False, reranker_model: str = "") -> RunReport:
    corpus = ingest_corpus(session=session, settings=settings, llm=llm, corpus_dir=corpus_dir,
                           brain_name="eval-corpus", reranker_model=reranker_model)
    session.flush()
    try:
        report = score_arm(session=session, settings=settings, llm=llm, judge=judge,
                           eval_set=eval_set, corpus=corpus, config_label=config_label)
    finally:
        if not keep_brain:
            teardown_brain(session, corpus.brain_id)
            session.flush()
    return report


def score_arm(*, session: Session, settings: Settings, llm: LLMProvider, judge: Judge | None,
              eval_set: EvalSet, corpus, config_label: str = "",
              reranker_override: str | None = None) -> RunReport:
    """Score one config (arm) against an ALREADY-INGESTED corpus. The per-query SAVEPOINT loop —
    extracted from run_eval so a single-ingest paired compare can run multiple arms against the
    same brain. `corpus` is a CorpusResult from ingest_corpus()."""
    # Carry any per-doc ingest skips onto the report up front (before the per-query loop) so they
    # surface even if every query errors — a skipped doc must never be silently lost.
    report = RunReport(config_label=config_label, skipped_corpus_docs=list(corpus.skipped))
    report.doc_usage = dict(getattr(corpus, "doc_usage", {}) or {})
    for q in eval_set.queries:
        # Per-query SAVEPOINT: a single query's failure (provider 429/timeout, DB hiccup)
        # must not void the whole arm — it would also leave the Session in a failed-txn
        # state and break the final teardown_brain. The savepoint scopes any partial write
        # (record_answer isn't called here, but retrieve()'s reads/anything else stay
        # contained) so a rollback drops ONLY this query — the ingested corpus survives.
        sp = session.begin_nested()
        try:
            row = _score_query(session, settings, llm, judge, eval_set.seed_k, q,
                               corpus.brain_id, corpus.source_id_by_label,
                               reranker_override=reranker_override)
            sp.commit()
        except Exception as exc:   # one query's failure must not sink the arm
            sp.rollback()
            row = QueryRow(query_id=q.id, content_type=q.content_type)
            row.multi_hop = q.multi_hop
            row.error = repr(exc)
        report.rows.append(row)
        report.by_content_type.setdefault(q.content_type, []).append(row)
        if row.multi_hop:
            report.by_multi_hop.setdefault("multi_hop", []).append(row)
    return report


def _passage_scores(q: "EvalQuery", seed_chunks, k: int) -> dict:
    """Passage-level recall from gold quotes vs the ranked retrieved chunk texts. NaN when the query
    has no passage labels (source-level-only queries are unaffected). `seed_chunks` is a list of
    SeedChunk (source_title + text), best-first."""
    quotes = [g.quote for g in q.gold_passages]
    texts = [sc.text for sc in seed_chunks]
    return {
        "passage_recall": passage_recall_at_k(texts, quotes, k),
        "all_passage_recall": all_passage_recall_at_k(texts, quotes, k),
    }


def _score_query(session, settings, llm, judge, seed_k, q: EvalQuery,
                 brain_id: uuid.UUID, source_id_by_label,
                 reranker_override: str | None = None) -> QueryRow:
    row = QueryRow(query_id=q.id, content_type=q.content_type)
    row.multi_hop = q.multi_hop
    # A citation is required only for a normal query that opts into must_cite (a no-answer query
    # rightly has none, and must_cite=False opts out) — drives the must_cite_pass aggregate.
    row.must_cite_applies = q.must_cite and not q.no_answer_expected

    # ONE retrieval per query: synthesize the answer from THIS retrieval and take citations from
    # it, so the judged context == the answer's context and we don't pay a second embed/KNN. We
    # mirror answer()'s composition but SKIP record_answer — eval runs must not pollute the
    # throwaway brain with answer pages / query events (and it's torn down anyway).
    #
    # meter LLM usage + wall-clock for THIS query's retrieve+synthesis only. The judge block
    # below stays OUTSIDE the capture so judge calls don't count toward the answer's cost.
    _t0 = time.monotonic()
    with usage_capture() as _meter:
        r = retrieve(session=session, settings=settings, llm=llm, brain_ids=[brain_id],
                     question=q.question, reranker_override=reranker_override)
        trace = r.trace
        seed_sources = trace.seed_source_ids if trace else []
        context_sources = trace.context_source_ids if trace else []
        row.seed_source_ids = seed_sources
        _title_by_id = {v: k for k, v in source_id_by_label.items()}
        row.seed_source_titles = [_title_by_id[s] for s in seed_sources if s in _title_by_id]
        gold_ids = {source_id_by_label[l] for l in q.relevant_source_ids if l in source_id_by_label}

        # G1 node_seed_recall (the direct proof): resolve the bridge's canonical entity name to its
        # node in THIS eval brain, then check whether that node was seeded into the walk. Independent
        # of no_answer (bridge queries are normal queries); NaN when there is no bridge OR the
        # canonical name matches no node (can't measure seeding of a node that was never extracted).
        if q.bridge is not None and trace is not None:
            from stoa.models import Node
            gold_node_id = session.execute(
                select(Node.id).where(Node.brain_id == brain_id,
                                      Node.name == q.bridge.canonical_name)
            ).scalars().first()
            if gold_node_id is not None:
                # nodes_for_chunks returns an UNORDERED set that is fed IN FULL to the PPR walk
                # (partitions.py) — so "was the gold node seeded?" is set membership, not a rank cut.
                # recall_at_k with a one-element gold set and a k spanning the whole seed set reduces
                # to exactly that 1.0/0.0 membership (reuses the shared metric for consistency).
                row.node_seed_recall = recall_at_k(
                    trace.seed_node_ids, {str(gold_node_id)},
                    k=max(len(trace.seed_node_ids), 1))

        if q.no_answer_expected:
            # correct decline: nothing gold to retrieve AND the answer should say so (checked below)
            pass
        else:
            row.seed_recall = recall_at_k(seed_sources, gold_ids, seed_k)
            row.context_recall = recall_at_k(context_sources, gold_ids, seed_k)
            row.ndcg = ndcg_at_k(seed_sources, gold_ids, seed_k)
            row.mrr_score = mrr(seed_sources, gold_ids)
            row.all_recall = all_recall_at_k(seed_sources, gold_ids, seed_k)
            seed_chunks = trace.seed_chunk_texts if trace else []
            ps = _passage_scores(q, seed_chunks, seed_k)
            row.passage_recall = ps["passage_recall"]
            row.all_passage_recall = ps["all_passage_recall"]
            if q.named_thing and q.relevant_source_ids:
                gold = source_id_by_label.get(q.relevant_source_ids[0])
                if gold:
                    row.named_thing_hit1 = hit_at_n(seed_sources, gold, 1)
                    row.named_thing_hit3 = hit_at_n(seed_sources, gold, 3)

        chat_llm = _chat_scoped_llm(session, llm, [brain_id])
        text = "".join(synthesize_stream(chat_llm, r)).strip()
    row.query_wall_ms = (time.monotonic() - _t0) * 1000.0
    _tot = _meter.totals()
    row.query_llm_calls = _tot.calls
    row.query_input_tokens = _tot.input_tokens
    # synthesis output isn't metered via stream(); count the produced text deterministically
    row.query_output_tokens = _tot.output_tokens + count_tokens(text, llm.inference_model_id)
    row.cited = len(r.citations) > 0
    if q.no_answer_expected:
        row.declined_correctly = 1.0 if _looks_like_decline(text) else 0.0
    if judge is not None:
        if q.expected_answer_points and not q.no_answer_expected:
            row.coverage = judge.answer_coverage(question=q.question, answer=text,
                                                 expected_points=q.expected_answer_points).score
        if not q.no_answer_expected:
            row.faithfulness = judge.faithfulness(answer=text,
                                                  context=r.context.text).score
        # answer-relevancy (reported, not gated this cycle). Guard on hasattr so the lightweight
        # _StubJudge used in wiring tests (no answer_relevancy method) stays unaffected; the real
        # Judge has it. Pass llm as the embedder — every LLMProvider exposes .embed().
        if not q.no_answer_expected and hasattr(judge, "answer_relevancy"):
            row.answer_relevancy = judge.answer_relevancy(
                question=q.question, answer=text, embedder=llm).score
    return row


def _looks_like_decline(text: str) -> bool:
    # Deliberately-simple keyword heuristic: a stand-in the LLM judge could own later (a real
    # "did the answer decline?" verdict). Kept here so a brain that declines in unscripted phrasing
    # isn't mismeasured forever — when promoted to the judge, delete this and call it instead.
    #
    # The phrase list is grounded in the real-model declines from the engine quality-gate run (a strong
    # model refuses in far richer phrasing than the original keyword list caught). Each phrase is
    # chosen to be specific enough that a genuine, confident answer won't trip it: we match the
    # *shape of a refusal* ("does not name/specify/state", "cannot/can't be determined", "not yet
    # determined", "unset", "no <X> number/figure") and avoid a bare "no"/"not" a real answer holds.
    # Markdown emphasis is stripped so **to be determined** matches "to be determined".
    t = text.lower().replace("*", "")
    phrases = (
        # the original keyword coverage
        "not enough information", "don't have", "do not have", "no information",
        "cannot find", "couldn't find", "i don't know",
        # "the context does not <verb>" refusals (specific verbs — not a bare "does not")
        "does not name", "doesn't name", "does not specify", "doesn't specify",
        "does not state", "doesn't state", "does not say", "doesn't say",
        "does not contain", "doesn't contain", "does not provide", "doesn't provide",
        "does not mention", "doesn't mention", "does not indicate", "doesn't indicate",
        "not specified", "not mentioned", "not stated", "not recorded",
        "not included in the provided context", "not in the provided context",
        # "cannot say / can't say" refusals
        "cannot say", "can't say", "cannot determine", "can't determine",
        # "(cannot / to be / not yet) determined" — only appear when declining
        "cannot be determined", "can't be determined", "to be determined",
        "not yet determined", "yet to be determined", "tbd", "unset",
        # "no <X> number/figure" — placeholder-value refusals for quantitative queries
        "no figure", "no number", "no headcount number", "no budget number",
    )
    return any(p in t for p in phrases)
