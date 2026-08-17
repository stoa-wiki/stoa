"""IRCoT-style ITERATIVE / multi-round RAG baseline — an additive CLIENT of the shipped engine.

The honest benchmark needs an "agentic loop" comparator so stoa's efficiency claim is grounded, not
asserted: stoa answers in ONE retrieval+synthesis pass, while a competitive multi-round RAG baseline
interleaves SEVERAL retrieve+reason rounds. This module implements that baseline as
Interleaved-Retrieval-with-Chain-of-Thought (IRCoT, Trivedi et al. 2023): each round retrieves for the
CURRENT reasoning frontier, appends one reasoning step, and repeats until the model declares an answer
(or a hard step cap). It then REPORTS its own cost — rounds, LLM calls, retrieval calls, output tokens
— so the comparison against stoa's single pass is quantitative and fair.

Additive-only: it IMPORTS and CALLS the shipped engine seams (`retrieve` / `synthesize_stream` /
`_chat_scoped_llm`) plus the eval usage/token seams, and edits NONE of them. Like `runner.py` (and
unlike the engine-independent `arms.py`), a baseline that MEASURES the engine must call it. Per the
standard IRCoT setup it retrieves with PLAIN VECTOR settings each round (`naive_settings`), so the
only difference from the `naive` arm is the LOOP — isolating "multi-round agentic reasoning" as the
variable under test."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.eval.bench.arms import naive_settings
from stoa.eval.usage import UsageRecord, record_usage, usage_capture
from stoa.providers.llm import LLMProvider
from stoa.providers.models import Task
# Bound as MODULE GLOBALS so a test can `monkeypatch.setattr(iterative_arm, "retrieve", fake)` (and
# likewise the synthesis primitive / chat-scoping helper) without patching the pipeline module itself.
from stoa.retrieval.pipeline import _chat_scoped_llm, retrieve, synthesize_stream  # noqa: F401
from stoa.tokens import count_tokens

log = logging.getLogger(__name__)

# The answer STOP marker: a reasoning step that declares the final answer. Recognizes "answer is:" and
# the bare "answer:", case-insensitively; the captured group is the answer text (rest of that line).
# `synthesize_stream` is imported+re-exported (F401) so it is a patchable module global AND documents the
# rejected alternative: we synthesize the FINAL answer with a direct chat_llm.complete over the ACCUMULATED
# IRCoT context (see _iterative loop) rather than synthesize_stream over only the LAST round's engine
# prompt — the direct-complete path is the faithful IRCoT read (all rounds' context + reasoning) and keeps
# ALL of the arm's LLM calls on one metered primitive (complete()), so the cost accounting is uniform.
_ANSWER_MARKER = re.compile(r"answer(?:\s+is)?\s*:\s*(.*)", re.IGNORECASE)


@dataclass
class IterativeResult:
    """The iterative baseline's answer PLUS its self-reported cost, so the benchmark can make an honest
    efficiency comparison against stoa's single pass.

    * ``answer`` — the extracted final answer (from the stop marker, or the final synthesis).
    * ``cited_sources`` — citation ``source_title``s, deduped, unioned across ALL rounds (first-seen order).
    * ``seed_source_ids`` — the ROUND-1 seed source ids (the baseline's initial retrieval, comparable to
      a single-shot arm's seeds).
    * ``context_source_ids`` — union of EVERY round's retrieved context source ids, first-seen order.
    * ``llm_calls`` — reasoning-step completions (one per round) PLUS one final synthesis when no marker
      fired. So ``llm_calls == rounds`` when a marker stopped the loop, else ``rounds + 1``.
    * ``retrieval_calls`` — one ``retrieve`` per round → always ``== rounds``.
    * ``output_tokens`` — total generated tokens: the metered total on a real provider (``complete()``
      meters at the boundary), or a deterministic count of ALL produced text (every reasoning step +
      the answer) as a fallback when nothing was metered (FakeLLM/eval) — never double-counted.
    * ``rounds`` — retrieve+reason rounds executed (== the marker step, else == the step cap).
    """

    answer: str = ""
    cited_sources: list[str] = field(default_factory=list)
    seed_source_ids: list[str] = field(default_factory=list)
    context_source_ids: list[str] = field(default_factory=list)
    llm_calls: int = 0
    retrieval_calls: int = 0
    output_tokens: int = 0
    rounds: int = 0


def _extract_answer(step_text: str) -> str | None:
    """Return the declared answer if ``step_text`` carries the stop marker, else None (case-insensitive
    ``answer is:`` / ``answer:``). The captured text is the answer; a BARE marker (nothing after it)
    falls back to the whole step so the loop still stops with a non-None (possibly empty) answer."""
    m = _ANSWER_MARKER.search(step_text or "")
    if not m:
        return None
    ans = m.group(1).strip()
    return ans if ans else (step_text or "").strip()


def _safe_complete(chat_llm: LLMProvider, prompt: str) -> str:
    """One blocking completion, NEVER raising: a malformed/failed LLM step degrades to '' (the loop
    treats an empty step as 'no marker' and continues; a failed final synth yields an empty answer),
    so one provider hiccup can't sink a multi-round run (repo resiliency rule)."""
    try:
        return (chat_llm.complete(prompt) or "").strip()
    except Exception:  # noqa: BLE001 — a provider hiccup on one step must not sink the loop
        log.warning("iterative_arm: an LLM reasoning/answer step failed; treating as empty",
                    exc_info=True)
        return ""


_REASON_INSTRUCTION = (
    "You are answering a question by iterative retrieval and reasoning (IRCoT). Using the retrieved "
    "context and the reasoning so far, write the SINGLE next reasoning step as one short sentence. "
    "If the answer is now derivable, INSTEAD output one line beginning exactly with 'So the answer is:' "
    "followed by the final answer."
)


def _context_block(context_texts: list[str], empty: str) -> str:
    return "\n".join(f"- {t}" for t in context_texts) or empty


def _reasoning_block(reasoning_steps: list[str], empty: str) -> str:
    return "\n".join(f"{i}. {s}" for i, s in enumerate(reasoning_steps, 1)) or empty


def _reasoning_prompt(question: str, context_texts: list[str], reasoning_steps: list[str]) -> str:
    return (f"{_REASON_INSTRUCTION}\n\nQuestion: {question}\n\n"
            f"Retrieved context:\n{_context_block(context_texts, '(no context retrieved yet)')}\n\n"
            f"Reasoning so far:\n{_reasoning_block(reasoning_steps, '(none yet)')}\n\n"
            "Next reasoning step:")


def _final_answer_prompt(question: str, context_texts: list[str], reasoning_steps: list[str]) -> str:
    return ("Using the retrieved context and reasoning below, answer the question directly and "
            f"concisely.\n\nQuestion: {question}\n\n"
            f"Retrieved context:\n{_context_block(context_texts, '(no context retrieved)')}\n\n"
            f"Reasoning:\n{_reasoning_block(reasoning_steps, '(none)')}\n\nFinal answer:")


def iterative_answer(*, session: Session, settings: Settings, llm: LLMProvider,
                     brain_ids: list, question: str, max_steps: int = 5,
                     retrieval_settings: Settings | None = None) -> IterativeResult:
    """Run the IRCoT iterative baseline and return a cost-reporting :class:`IterativeResult`.

    LOOP (each round = one retrieve + one reasoning step):
      1. query := ``question`` on round 1, else the PRIOR reasoning step (the reasoning frontier);
      2. ``retrieve`` with ``retrieval_settings`` (default ``naive_settings`` — plain vector each round),
         ``retrieval_calls += 1``; accumulate the trace's seed ids (round 1 only), the union of context
         ids, the seed chunk TEXTS (into the reasoning context), and the citation source_titles;
      3. ONE reasoning completion via ``chat_llm.complete`` (``llm_calls += 1``);
      4. if the step carries the answer marker → extract it and STOP (``rounds`` = this step);
      5. else append the step and continue, up to ``max_steps`` (a HARD cap, clamped to >= 1).
    When no marker fired within the cap, ONE final synthesis runs over the accumulated context
    (``chat_llm.complete``, ``llm_calls += 1``) — so ``llm_calls == rounds`` (marker) or ``rounds + 1``.

    Robust by design: an LLM step never raises (``_safe_complete``); sources are deduped; the whole run
    is metered by ``usage_capture`` for ``output_tokens`` with a deterministic produced-text fallback
    when the meter saw nothing (FakeLLM/eval), mirroring ``closed_book_answer`` so cost is nonzero under
    FakeLLM yet never double-counted on a real provider."""
    rset = retrieval_settings if retrieval_settings is not None else naive_settings(settings)
    steps_cap = max(1, int(max_steps))            # a loop runs at least one round
    chat_llm = _chat_scoped_llm(session, llm, brain_ids)   # resolved ONCE (same provider every round)

    reasoning_steps: list[str] = []
    context_texts: list[str] = []                 # retrieved chunk texts fed into the reasoning prompt
    seed_source_ids: list[str] = []
    context_source_ids: list[str] = []
    cited_sources: list[str] = []
    _ctx_seen: set[str] = set()
    _cite_seen: set[str] = set()
    produced_texts: list[str] = []                # every generated text, for the deterministic fallback

    answer: str | None = None
    llm_calls = 0
    retrieval_calls = 0
    rounds = 0

    with usage_capture() as meter:
        for step in range(1, steps_cap + 1):
            rounds = step
            query = question if step == 1 else (reasoning_steps[-1] if reasoning_steps else question)
            r = retrieve(session=session, settings=rset, llm=llm,
                         brain_ids=brain_ids, question=query)
            retrieval_calls += 1

            trace = getattr(r, "trace", None)
            if trace is not None:
                if step == 1:
                    seed_source_ids = list(getattr(trace, "seed_source_ids", []) or [])
                for sid in (getattr(trace, "context_source_ids", []) or []):
                    if sid not in _ctx_seen:
                        _ctx_seen.add(sid)
                        context_source_ids.append(sid)
                for sc in (getattr(trace, "seed_chunk_texts", []) or []):
                    txt = getattr(sc, "text", "")
                    if txt:
                        context_texts.append(txt)
            for c in (getattr(r, "citations", []) or []):
                title = getattr(c, "source_title", "")
                if title and title not in _cite_seen:
                    _cite_seen.add(title)
                    cited_sources.append(title)

            step_text = _safe_complete(chat_llm, _reasoning_prompt(question, context_texts,
                                                                   reasoning_steps))
            llm_calls += 1
            produced_texts.append(step_text)

            extracted = _extract_answer(step_text)
            if extracted is not None:
                answer = extracted
                break
            reasoning_steps.append(step_text)

        if answer is None:
            # No explicit marker within the step cap → ONE final synthesis over the ACCUMULATED IRCoT
            # context (direct complete, not synthesize_stream — see module docstring for why).
            final_text = _safe_complete(chat_llm, _final_answer_prompt(question, context_texts,
                                                                       reasoning_steps))
            llm_calls += 1
            produced_texts.append(final_text)
            # If the final synth itself declared a marker, honor it; else the text IS the answer.
            extracted = _extract_answer(final_text)
            answer = extracted if extracted is not None else final_text

        # Output tokens: real providers meter complete() at the boundary (record_usage → this meter);
        # FakeLLM/eval meter NOTHING, so fall back to a deterministic count of ALL produced text (every
        # reasoning step + the answer). Guarded on meter==0 so a real provider is never double-counted
        # (same discipline as closed_book_answer). Recorded INTO the meter so the read below is single.
        if meter.totals().output_tokens == 0:
            produced = "\n".join(t for t in produced_texts if t)
            record_usage(UsageRecord(task=Task.CHAT.value,
                                     output_tokens=count_tokens(produced, chat_llm.inference_model_id)))
    output_tokens = meter.totals().output_tokens

    return IterativeResult(
        answer=(answer or "").strip(),
        cited_sources=cited_sources,
        seed_source_ids=seed_source_ids,
        context_source_ids=context_source_ids,
        llm_calls=llm_calls,
        retrieval_calls=retrieval_calls,
        output_tokens=int(output_tokens),
        rounds=rounds,
    )
