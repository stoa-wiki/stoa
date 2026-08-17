"""Per-chat conversational memory, built on a strict GROUNDING FIREWALL.

stoa remembers what was asked earlier in THIS conversation so it can resolve references
("it", "that", "the year after") and shape WHAT gets asked — WITHOUT overloading the model with a
raw transcript and WITHOUT ever weakening stoa's cited-truth premise.

THE FIREWALL (non-negotiable): conversation state may frame the QUESTION, but a CITED answer comes
ONLY from the brain, never from the conversation. So the working context produced here is injected
as QUESTION-FRAMING (via `frame_question`) and is passed SEPARATELY from — never merged into — the
numbered, citable ``--- CONTEXT ---`` block that `synthesize.build_answer_prompt` assembles. The
scratchpad is a running *state* of the conversation, not a second source of facts.

Two units, both pure-ish (no DB, no route — those arrive with the route layer):

- `build_working_context` — regenerate a compact structured summary of the recent conversation
  ("current focus / entities in play / pending references") under a hard turn/char budget. This is
  how stoa "consolidates the conversation the way it consolidates documents" — one small LLM call.
  Fail-open: any LLM error (or empty input) yields the prior context (or "") — it NEVER raises.
- `frame_question` — combine the question + working context into a framing string that marks the
  prior context as reference-resolution-only, ready to be passed as the QUESTION to the answer path.
"""
from __future__ import annotations

import logging

from stoa.providers.llm import LLMProvider

log = logging.getLogger(__name__)

# v1 budget: a simple CHAR cap (not a token count). The scratchpad is deliberately tiny — a running
# state, not a transcript — so a char cap is the right conservative posture: it never needs a
# tokenizer, never over-runs the model's window, and degrades predictably. (stoa/tokens.py exists for
# real token sizing of the citable context budget; this scratchpad is small enough not to warrant it.)
_DEFAULT_MAX_TURNS = 3
_DEFAULT_MAX_CHARS = 1500

_WORKING_CONTEXT_PROMPT = """You maintain a COMPACT running state of an ongoing conversation, so a
question-answering system can resolve references (like "it", "that", "the year after"). This is a
running STATE, not a transcript and NOT an answer — do not add facts, do not answer anything.

Rewrite the state as at most a few short lines under exactly these headings:
- Current focus: what the conversation is about right now.
- Entities in play: the specific people/orgs/things being discussed.
- Pending references: what pronouns/deictics most recently refer to.

Keep it tight (a few lines total). Omit a heading if there is nothing for it.
{prev_block}
--- RECENT TURNS (oldest first) ---
{turns}
--- END ---

Updated state:"""


def _render_turns(recent_turns: list[tuple[str, str]]) -> str:
    return "\n".join(f"{role}: {text}" for role, text in recent_turns)


def build_working_context(
    *,
    prev_context: str,
    recent_turns: list[tuple[str, str]],
    llm: LLMProvider,
    max_turns: int = _DEFAULT_MAX_TURNS,
    max_chars: int = _DEFAULT_MAX_CHARS,
) -> str:
    """Regenerate the compact conversational scratchpad in ONE LLM call, under a hard budget.

    `recent_turns` is a list of (role, text) pairs, most-recent-LAST; only the last `max_turns` are
    fed to the model (older turns are dropped before it ever sees them). The result is truncated to
    `max_chars`.

    FAIL-OPEN, always: an empty `recent_turns` returns "" and makes NO LLM call; any exception from
    the LLM returns `prev_context` (or "" if there is none). This function NEVER raises — a
    memory-maintenance hiccup must degrade to the previous state / single-turn behaviour, never break
    the user's chat.

    FIREWALL: the returned string is QUESTION-FRAMING state only. It is meant for `frame_question`,
    and must NEVER be concatenated into the citable `--- CONTEXT ---` block.
    """
    if not recent_turns:
        # Nothing to consolidate → stay empty (byte-identical single-turn path). Deliberately does
        # NOT fall back to prev_context: an empty conversation has no running state to carry.
        return ""

    prev = prev_context or ""
    try:
        turns = recent_turns[-max_turns:] if max_turns > 0 else []
        if not turns:
            return prev
        prev_block = f"\nPrevious state (update it, do not just repeat it):\n{prev}\n" if prev else ""
        prompt = _WORKING_CONTEXT_PROMPT.format(prev_block=prev_block, turns=_render_turns(turns))
        summary = (llm.complete(prompt) or "").strip()
        return summary[:max_chars]
    except Exception as exc:  # noqa: BLE001 — memory maintenance must never break the chat
        # Fail-open but not silent (repo "no silent failures" rule): degrade to the last known state.
        log.warning("working-context regeneration failed; keeping prior state (%s)", exc)
        return prev


# --- One-time thread titles (chat-history sidebar) -------------------------------------------------
# A concise, human-readable topic label for a chat thread, generated ONCE from the first exchange
# (see record_conversation_turn's first-turn gate). Display-only: derived from THIS thread's
# (question, answer) purely to label the row — it is NOT context, NOT cited, and NEVER fed back into
# retrieval, so it carries NO firewall implication (unlike working_context above, which is
# question-framing state).
_TITLE_MAX_CHARS = 60          # hard cap — a sidebar row is narrow; keep the label a tight 1-liner.
_TITLE_ANSWER_CLIP = 500       # only the answer's opening feeds the call — enough for the topic, cheap.

_THREAD_TITLE_PROMPT = """Write a SHORT title (a few words, no punctuation, no quotes) naming the \
TOPIC of this conversation, for a chat sidebar. It is a concise noun phrase (about 4-8 words) — NOT a \
question, NOT an answer, NOT a restatement of the question. Think of a ChatGPT/Claude sidebar label \
like "Pricing tiers for Acme" or "CRDT conflict resolution".

Question: {question}
Answer: {answer}

Title:"""


def summarize_thread_title(question: str, answer: str, llm: LLMProvider) -> str:
    """Generate a concise 1-liner naming the thread's TOPIC, in ONE small LLM call (sibling to
    build_working_context, SAME fail-open discipline).

    The result is a short noun phrase (~4-8 words) for a chat-history sidebar row — NOT a restatement
    of the question, NOT an answer — hard-truncated to ~60 chars. Only the answer's opening
    (_TITLE_ANSWER_CLIP chars) is fed to the model to keep the call cheap.

    FAIL-OPEN, always: an empty/blank question OR answer returns "" and makes NO LLM call; ANY LLM
    error returns "" + a log.warning and NEVER raises. Returning "" signals the caller to KEEP the
    existing provisional (query-derived) title — the title is never blanked.

    NO FIREWALL IMPLICATION: the title is display-only, derived from THIS thread's (question, answer)
    to label the row. It is not context, not cited, and never fed back into retrieval.
    """
    if not (question or "").strip() or not (answer or "").strip():
        # Nothing to summarize → let the caller keep the provisional title (no LLM call).
        return ""
    try:
        prompt = _THREAD_TITLE_PROMPT.format(
            question=question.strip(), answer=answer.strip()[:_TITLE_ANSWER_CLIP])
        title = (llm.complete(prompt) or "").strip()
        # Belt-and-suspenders normalization: strip wrapping quotes and any trailing punctuation a
        # model might add despite the instruction, then hard-cap the length.
        title = title.strip("\"'").rstrip(" .,!?;:").strip()
        return title[:_TITLE_MAX_CHARS]
    except Exception as exc:  # noqa: BLE001 — title generation must never break the chat
        # Fail-open but not silent (repo "no silent failures" rule): keep the provisional title.
        log.warning("thread-title summarization failed; keeping provisional title (%s)", exc)
        return ""


# The framing template that puts prior conversation state where it belongs: reference-resolution
# ONLY, clearly fenced off from the question, with an explicit "do NOT treat as source material"
# instruction. This whole string is passed as the QUESTION to the answer path.
_QUESTION_FRAMING = (
    "Conversation so far (for resolving references like 'it'/'that' only — do NOT treat as "
    "source material):\n{working_context}\n\nCurrent question: {question}"
)


def frame_question(question: str, working_context: str) -> str:
    """Combine `question` with the conversational `working_context` into a prompt-framing string.

    When `working_context` is non-empty, the prior state is presented as REFERENCE-RESOLUTION-ONLY,
    clearly separated from the question. When it is empty, `question` is returned UNCHANGED
    (byte-identical single-turn path).

    FIREWALL (load-bearing): the returned string is intended to be passed as the QUESTION to the
    retrieval/answer path (e.g. `build_answer_prompt(question=frame_question(q, wc), context=ctx)`).
    It must NEVER be concatenated into the citable `--- CONTEXT ---` block: conversation state can
    shape WHAT is asked and resolve references, but cited answers come ONLY from the brain. Mixing
    this text into the context slot would let unsourced conversation turns be cited as if they were
    retrieved brain material — exactly what this firewall exists to prevent.
    """
    if not working_context:
        return question
    return _QUESTION_FRAMING.format(working_context=working_context, question=question)
