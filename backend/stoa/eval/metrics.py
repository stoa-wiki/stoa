"""Pure retrieval/ranking metrics — no DB, no LLM, no I/O. Binary relevance.

All `ranked_ids` are best-first; relevance is a set of gold ids. Functions dedupe the
ranked list while preserving order (a source repeated across chunks counts once).
Formulas per standard IR definitions (Pinecone/Weaviate/BEIR).
"""
from __future__ import annotations

import math


def _dedupe(ranked_ids: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in ranked_ids:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def recall_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """Fraction of gold ids present in the top-k (deduped). NaN when no gold (undefined)."""
    if not relevant_ids:
        return math.nan
    if k <= 0:
        return 0.0
    topk = set(_dedupe(ranked_ids)[:k])
    return len(topk & relevant_ids) / len(relevant_ids)


def hit_rate_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """1.0 if at least one gold id is in the top-k, else 0.0."""
    if not relevant_ids:
        return math.nan
    if k <= 0:
        return 0.0
    topk = set(_dedupe(ranked_ids)[:k])
    return 1.0 if topk & relevant_ids else 0.0


def mrr(ranked_ids: list[str], relevant_ids: set[str]) -> float:
    """Reciprocal rank of the first relevant id (1-based). 0.0 if none relevant."""
    if not relevant_ids:
        return math.nan
    for i, x in enumerate(_dedupe(ranked_ids), start=1):
        if x in relevant_ids:
            return 1.0 / i
    return 0.0


def ndcg_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """Binary-gain nDCG@k. gain=1 for a relevant id, 0 otherwise; discount=1/log2(rank+1).
    IDCG = the same gains in ideal order (all relevant first). NaN when no gold."""
    if not relevant_ids:
        return math.nan
    if k <= 0:
        return 0.0
    ranked = _dedupe(ranked_ids)[:k]
    dcg = sum(1.0 / math.log2(i + 2) for i, x in enumerate(ranked) if x in relevant_ids)
    ideal_n = min(len(relevant_ids), k)
    idcg = sum(1.0 / math.log2(i + 2) for i in range(ideal_n))
    return dcg / idcg if idcg else 0.0


def hit_at_n(ranked_ids: list[str], gold_id: str, n: int) -> float:
    """Named-thing metric: 1.0 if the single gold id is within the top-n (deduped)."""
    if n <= 0:
        return 0.0
    return 1.0 if gold_id in _dedupe(ranked_ids)[:n] else 0.0


def all_recall_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    """1.0 iff EVERY gold id is within the top-k (deduped), else 0.0 (HippoRAG All-Recall — the
    multi-hop completeness metric). NaN when no gold (undefined)."""
    if not relevant_ids:
        return math.nan
    if k <= 0:
        return 0.0
    topk = set(_dedupe(ranked_ids)[:k])
    return 1.0 if relevant_ids <= topk else 0.0


def _normalize(text: str) -> str:
    """Case-fold + collapse all whitespace runs to single spaces, so a verbatim gold quote matches
    a retrieved chunk regardless of re-chunking's whitespace/line-wrapping. Pure."""
    return " ".join((text or "").split()).casefold()


def passage_recall_at_k(retrieved_chunk_texts: list[str], gold_quotes: list[str], k: int) -> float:
    """Fraction of `gold_quotes` whose normalized text is a substring of any of the top-k retrieved
    chunk texts (rebuild-stable: matches by TEXT, not chunk id). NaN when no gold quotes."""
    if not gold_quotes:
        return math.nan
    if k <= 0:
        return 0.0
    hay = " \n ".join(_normalize(c) for c in retrieved_chunk_texts[:k])
    found = sum(1 for q in gold_quotes if _normalize(q) in hay)
    return found / len(gold_quotes)


def all_passage_recall_at_k(retrieved_chunk_texts: list[str], gold_quotes: list[str], k: int) -> float:
    """1.0 iff EVERY gold quote is found in the top-k retrieved chunk texts, else 0.0. NaN when no
    gold quotes. The passage-level analogue of all_recall_at_k for multi-hop."""
    if not gold_quotes:
        return math.nan
    if k <= 0:
        return 0.0
    hay = " \n ".join(_normalize(c) for c in retrieved_chunk_texts[:k])
    return 1.0 if all(_normalize(q) in hay for q in gold_quotes) else 0.0


from dataclasses import dataclass


@dataclass(frozen=True)
class McNemarResult:
    b_fixed: int      # queries A failed but B passed (B's wins)
    b_broke: int      # queries A passed but B failed (B's regressions)
    n_discordant: int
    p_value: float    # exact two-sided binomial (p=0.5); 1.0 when no discordant pairs


def mcnemar(a_pass: list[bool], b_pass: list[bool]) -> McNemarResult:
    """Exact (binomial) two-sided McNemar test for paired binary outcomes on the SAME
    queries. Depends only on discordant pairs — which is why a small paired set (~20–40)
    can be decisive. p = min(1, 2·Σ_{i=0..min(b,c)} C(n,i)·0.5^n)."""
    if len(a_pass) != len(b_pass):
        raise ValueError("a_pass and b_pass must align (same queries, same order)")
    b_broke = sum(1 for a, bb in zip(a_pass, b_pass) if a and not bb)
    b_fixed = sum(1 for a, bb in zip(a_pass, b_pass) if not a and bb)
    n = b_broke + b_fixed
    if n == 0:
        return McNemarResult(b_fixed=0, b_broke=0, n_discordant=0, p_value=1.0)
    lo = min(b_broke, b_fixed)
    tail = sum(math.comb(n, i) for i in range(lo + 1)) * (0.5 ** n)
    return McNemarResult(b_fixed=b_fixed, b_broke=b_broke, n_discordant=n,
                         p_value=min(1.0, 2.0 * tail))
