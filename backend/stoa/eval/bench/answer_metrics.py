"""Standard SQuAD/HotpotQA answer scorers for the honest benchmark — no DB, no LLM, no network.

These are the whole-answer correctness metrics the public multi-hop QA benchmarks report
(SQuAD v1.1/v2.0, HotpotQA, 2WikiMultiHopQA, MuSiQue). They are PURE and deterministic — a
score is reproducible from its recorded inputs — so our published numbers are the SAME metric,
computed the SAME way, as the leaderboards we compare against. Two families live here:

* ``exact_match`` / ``token_f1`` / ``answer_scores`` — a GENERATED answer scored against a gold
  answer (plus accepted aliases), taking the best (MAX) over the golds. EM is normalized
  whole-string equality; F1 is the SQuAD token-level overlap F1.
* ``support_f1`` — RETRIEVED supporting sources scored against the gold supporting set
  (the HotpotQA/MuSiQue "Support F1"): set-based precision/recall/F1, order-insensitive.

``normalize_answer`` is the canonical SQuAD normalization, reproduced EXACTLY (lowercase →
drop ASCII punctuation → drop the articles a/an/the as whole words → collapse whitespace).
The order is load-bearing: whitespace is fixed AFTER article removal, so the space an article
leaves behind is collapsed and the returned string has clean edges. This is intentionally
NOT the punctuation-then-\\w+ tokenization used by ``scoring.py`` — that module's
``answer_point_f1`` is a different metric (best-window multi-point coverage); this module is
the standard whole-answer EM/F1 the leaderboards use, so it must match their reference byte
for byte, including the quirk that ONLY ASCII ``string.punctuation`` is stripped (Unicode
punctuation such as an em dash or a curly apostrophe is retained).
"""
from __future__ import annotations

import re
import string
from collections import Counter

# Whole-word articles a/an/the (the SQuAD reference uses exactly ``r"\b(a|an|the)\b"``).
_ARTICLES_RE = re.compile(r"\b(a|an|the)\b")

# ASCII punctuation to drop — the canonical reference uses ``set(string.punctuation)``, so
# Unicode punctuation (em dash, curly quotes, …) is deliberately NOT removed.
_PUNCT = frozenset(string.punctuation)

# HotpotQA special answers: for these a mismatch scores 0 F1 (no partial token credit) so a
# verbose or opposite answer to a yes/no question can't earn overlap points.
_SPECIAL_ANSWERS = frozenset({"yes", "no", "noanswer"})


def normalize_answer(s: str) -> str:
    """The canonical SQuAD ``normalize_answer``: lowercase; drop ASCII punctuation; drop the
    articles ``a``/``an``/``the`` as whole words; collapse and strip whitespace.

    Reproduces the SQuAD v1.1 reference exactly, INCLUDING the operation order
    ``white_space_fix(remove_articles(remove_punc(lower(s))))`` — article removal happens
    BEFORE the whitespace fix, so e.g. ``"The White House" -> "white house"`` (the space the
    dropped article leaves behind is collapsed, no leading space remains). Only ASCII
    ``string.punctuation`` is stripped; Unicode punctuation is preserved. Pure; ``None`` → ``""``.
    """
    text = (s or "").lower()
    text = "".join(ch for ch in text if ch not in _PUNCT)  # remove_punc
    text = _ARTICLES_RE.sub(" ", text)                      # remove_articles
    return " ".join(text.split())                           # white_space_fix


def _tokens(s: str) -> list[str]:
    """Normalized answer tokens: ``normalize_answer(s).split()``. Pure; empty/None → []."""
    return normalize_answer(s).split()


def exact_match(prediction: str, golds: list[str]) -> float:
    """SQuAD exact match: 1.0 if ``normalize_answer(prediction)`` equals the normalized form of
    ANY gold, else 0.0. Empty ``golds`` → 0.0 (no gold to match). This is the standard EM taken
    as the MAX over the accepted golds (gold answer + aliases)."""
    if not golds:
        return 0.0
    norm_pred = normalize_answer(prediction)
    return 1.0 if any(norm_pred == normalize_answer(g) for g in golds) else 0.0


def _f1_single(prediction: str, gold: str) -> float:
    """SQuAD token-level F1 of one prediction against one gold (the per-pair kernel).

    Combines the SQuAD v2.0 no-answer handling with the HotpotQA special-answer guard:

    * HotpotQA guard — if EITHER side normalizes to ``yes``/``no``/``noanswer`` and the two
      normalized strings differ, F1 = 0.0 (a wrong/verbose answer earns no token overlap).
    * SQuAD v2 no-answer — if either token list is empty, F1 = 1.0 iff BOTH are empty
      (they "agree" on no-answer), else 0.0.
    * otherwise — multiset (min-multiplicity) token overlap: precision = common/|pred|,
      recall = common/|gold|, F1 = 2·p·r/(p+r); 0.0 when there is no overlap.
    """
    norm_pred = normalize_answer(prediction)
    norm_gold = normalize_answer(gold)
    if norm_pred in _SPECIAL_ANSWERS and norm_pred != norm_gold:
        return 0.0
    if norm_gold in _SPECIAL_ANSWERS and norm_pred != norm_gold:
        return 0.0
    pred_toks = norm_pred.split()
    gold_toks = norm_gold.split()
    if not pred_toks or not gold_toks:
        # No-answer convention: agree (both empty) → 1.0, else 0.0.
        return 1.0 if pred_toks == gold_toks else 0.0
    num_same = sum((Counter(pred_toks) & Counter(gold_toks)).values())
    if num_same == 0:
        return 0.0
    precision = num_same / len(pred_toks)
    recall = num_same / len(gold_toks)
    return 2 * precision * recall / (precision + recall)


def token_f1(prediction: str, golds: list[str]) -> float:
    """SQuAD token-level F1 of ``prediction`` against the accepted ``golds``, taking the MAX
    (best-matching gold). Empty ``golds`` → 0.0. See ``_f1_single`` for the per-pair rules
    (multiset overlap + the SQuAD-v2 no-answer and HotpotQA yes/no/noanswer edge cases)."""
    if not golds:
        return 0.0
    return max(_f1_single(prediction, g) for g in golds)


def answer_scores(prediction: str, gold: str, aliases: list[str] | None = None) -> dict:
    """Convenience wrapper: score one prediction against a gold answer plus accepted aliases.

    ``golds = [gold] + (aliases or [])``; returns ``{"em": exact_match(...), "f1": token_f1(...)}``
    (both taken as the MAX over the golds, so hitting any accepted alias earns full credit)."""
    golds = [gold, *(aliases or [])]
    return {"em": exact_match(prediction, golds), "f1": token_f1(prediction, golds)}


def support_f1(predicted_support: list[str], gold_support: list[str]) -> dict:
    """Set-based precision/recall/F1 of retrieved supporting sources vs the gold supporting set
    (the HotpotQA/MuSiQue "Support F1").

    Supporting-source identifiers are compared as a SET — order-insensitive and de-duplicated
    (surrounding whitespace stripped, blanks dropped; matching is otherwise exact, so distinct
    identifiers stay distinct). With ``tp = |pred ∩ gold|``: precision = tp/|pred|,
    recall = tp/|gold|, F1 = 2·p·r/(p+r). Both empty → all 1.0 (agree on "no support needed");
    exactly one empty → all 0.0. Returns ``{"precision", "recall", "f1"}``.
    """
    pred = {t for t in (s.strip() for s in predicted_support) if t}
    gold = {t for t in (s.strip() for s in gold_support) if t}
    if not pred and not gold:
        return {"precision": 1.0, "recall": 1.0, "f1": 1.0}
    if not pred or not gold:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    tp = len(pred & gold)
    precision = tp / len(pred)
    recall = tp / len(gold)
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"precision": precision, "recall": recall, "f1": f1}
