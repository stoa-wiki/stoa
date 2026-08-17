"""The adaptive retrieval gate — pure, no DB, no LLM, no trained model.

A cheap per-query decision about which expensive/risky retrieval mechanisms fire:
  - suppress the RERANKER on exact-term lookups (its MEASURED harm — reranking demoted every exact-term
    query) OR when cheap retrieval is already confident;
  - fire the PPR walk only when retrieval looks LOW-confidence (it's a no-op when hybrid already
    nailed the answer; additive-safe so mis-gating it is harmless).

Two cheap signals (research-backed):
  Family A  high-precision exact-term heuristics on the question (quoted strings, identifier/code/
            path/version/uuid/hex patterns) — governs the RERANKER (where the harm is).
  Family B  rank-based CROSS-ARM AGREEMENT — do the vector and lexical arms independently rank the
            same chunks at the top? Computed on RANKS not scores, so it dodges the confirmed caveat
            that RRF/cosine/BM25 scores are not calibrated relevance. Governs BOTH.

Abstain to the safe default: a mechanism is suppressed ONLY on a confident signal; anything ambiguous
permits it to run. (A confidently-wrong gate is worse than always-on.)"""
from __future__ import annotations

import re
from dataclasses import dataclass

from stoa.retrieval.schemas import SeedHit

# Conservative, high-precision exact-term tells. Lean conservative: a false positive only suppresses
# the (off-by-default) reranker, which is harmless — but we still want precision so plain
# conceptual questions keep the reranker when it's enabled.
# A genuine quoted phrase. Double-quotes match freely; single-quotes ONLY when the opening quote is
# at a phrase boundary (start or after whitespace) — so contractions ("what's the team's…") are NOT
# mistaken for quote delimiters (a false positive would wrongly suppress the reranker on a plain
# conversational question). High precision is the requirement for this Family-A signal.
_QUOTED_DOUBLE = re.compile(r'"[^"]+"')
_QUOTED_SINGLE = re.compile(r"(?:^|\s)'[^']+'")
_IDENTIFIER_PATTERNS = [
    re.compile(r"\b[A-Z]{2,}-\d{2,}\b"),                       # HEL-503  (error/status code)
    re.compile(r"\b[A-Z]{2,}-\d?x{1,3}\b", re.I),              # ORI-4xx  (code family)
    re.compile(r"\bv\d+\.\d+(?:\.\d+)?\b"),                    # v2.1.0   (version)
    re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),  # uuid
    re.compile(r"\b0x[0-9a-f]+\b", re.I),                      # 0xDEADBEEF (hex)
    re.compile(r"\b[\w-]+/[\w./-]+\.[A-Za-z]{1,6}\b"),         # src/foo/bar.py (path-like token)
    re.compile(r"\b\w+::\w+\b"),                               # Foo::bar (scoped identifier)
]


@dataclass
class GateDecision:
    rerank: bool          # may the reranker fire (if otherwise configured + worthwhile)?
    ppr: bool             # may the PPR walk fire (if retrieval_ppr is on)?
    reason: str           # short human label for the trace/note


def _is_exact_term(question: str) -> bool:
    """Family A: does the question carry a high-precision exact-term tell (quoted phrase or an
    identifier/code/path/version/uuid/hex pattern)? Such queries are the slice the cross-encoder
    reranker MEASURABLY demotes, so we skip reranking them."""
    if _QUOTED_DOUBLE.search(question) or _QUOTED_SINGLE.search(question):
        return True
    return any(p.search(question) for p in _IDENTIFIER_PATTERNS)


def _cross_arm_agreement(per_arm_hits: list[list[SeedHit]], topk: int) -> int:
    """Family B: how many (kind, ref_id) appear in the top-`topk` of MORE THAN ONE arm. Rank-based
    (uses list position, since each arm arrives rank-ordered best-first), so it's free of any score
    calibration. Single-arm / empty → 0 (never manufacture confidence from one signal)."""
    arms = [a for a in per_arm_hits if a]
    if len(arms) < 2:
        return 0
    k = max(0, topk)                                           # negative topk → no top-k (0), never a wrong slice
    counts: dict[tuple[str, str], int] = {}
    for arm in arms:
        for key in {(h.kind, h.ref_id) for h in arm[:k]}:      # each arm counts a key at most once
            counts[key] = counts.get(key, 0) + 1
    # "confident" agreement = a key appearing in AT LEAST TWO arms (not all) — with 3+ arms (multi-
    # embedder groups + lexical) this stays sane: more arms only make a key easier to reach the ≥2
    # threshold. gate_agreement_min then requires that many such shared keys.
    return sum(1 for c in counts.values() if c >= 2)


def retrieval_gate(question: str, per_arm_hits: list[list[SeedHit]], *,
                   agreement_topk: int, agreement_min: int) -> GateDecision:
    """The per-query decision. Independent rerank/ppr calls:
      rerank = not (exact_term or confident)   — skip on harm-risk OR high confidence; else run
      ppr    = not confident                   — skip only when already confident; else run
    """
    exact_term = _is_exact_term(question)
    agreement = _cross_arm_agreement(per_arm_hits, agreement_topk)
    confident = agreement >= agreement_min

    rerank = not (exact_term or confident)
    ppr = not confident

    if exact_term and not confident:
        reason = "exact-term lookup → reranker skipped"
    elif confident:
        reason = f"high confidence (cross-arm agreement {agreement}) → rerank+graph skipped"
    else:
        reason = "low confidence → rerank+graph walk"
    return GateDecision(rerank=rerank, ppr=ppr, reason=reason)
