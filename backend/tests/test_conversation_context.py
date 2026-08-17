"""The bounded working-context builder + question-framing (the Layer-1 units).

These exercise the GROUNDING FIREWALL: conversation state may frame WHAT is asked, but never
becomes citable source material. build_working_context is the LLM-maintained scratchpad (fail-open,
budgeted); frame_question wires it in as reference-resolution-only, never into the citable context.
"""
from stoa.providers.llm import FakeLLM
from stoa.retrieval.conversation import (
    build_working_context,
    frame_question,
    summarize_thread_title,
)
from stoa.retrieval.schemas import ContextBlock
from stoa.retrieval.synthesize import build_answer_prompt


class _PromptRecordingLLM(FakeLLM):
    """FakeLLM that records the last prompt complete() saw (mirrors test_ingest_describe)."""

    def __init__(self, responses):
        super().__init__(responses=responses)
        self.last_prompt = ""
        self.complete_calls = 0

    def complete(self, prompt: str) -> str:
        self.last_prompt = prompt
        self.complete_calls += 1
        return super().complete(prompt)


class _BoomLLM(FakeLLM):
    """FakeLLM whose complete() raises — for the fail-open path."""

    def complete(self, prompt: str) -> str:
        raise RuntimeError("model unreachable")


# ---------------------------------------------------------------------------
# build_working_context
# ---------------------------------------------------------------------------

def test_build_working_context_returns_llm_summary():
    llm = FakeLLM(responses=["Current focus: Acme revenue. Entities: Acme. Pending: 'it' = Acme."])
    out = build_working_context(
        prev_context="",
        recent_turns=[("user", "Tell me about Acme."), ("assistant", "Acme is a company.")],
        llm=llm,
    )
    assert out == "Current focus: Acme revenue. Entities: Acme. Pending: 'it' = Acme."


def test_build_working_context_only_passes_last_max_turns_to_llm():
    llm = _PromptRecordingLLM(responses=["summary"])
    turns = [
        ("user", "OLDEST_TURN_ONE"),
        ("assistant", "OLDEST_TURN_TWO"),
        ("user", "KEEP_TURN_A"),
        ("assistant", "KEEP_TURN_B"),
        ("user", "KEEP_TURN_C"),
    ]
    build_working_context(prev_context="", recent_turns=turns, llm=llm, max_turns=3)
    assert "KEEP_TURN_A" in llm.last_prompt
    assert "KEEP_TURN_B" in llm.last_prompt
    assert "KEEP_TURN_C" in llm.last_prompt
    # The turns beyond the budget are dropped before the LLM ever sees them.
    assert "OLDEST_TURN_ONE" not in llm.last_prompt
    assert "OLDEST_TURN_TWO" not in llm.last_prompt


def test_build_working_context_truncates_to_max_chars():
    llm = FakeLLM(responses=["Z" * 5000])
    out = build_working_context(
        prev_context="",
        recent_turns=[("user", "hi")],
        llm=llm,
        max_chars=1500,
    )
    assert len(out) <= 1500
    assert out == "Z" * 1500


def test_build_working_context_empty_turns_returns_empty_and_makes_no_llm_call():
    llm = _PromptRecordingLLM(responses=["should-not-be-used"])
    out = build_working_context(prev_context="", recent_turns=[], llm=llm)
    assert out == ""
    assert llm.complete_calls == 0


def test_build_working_context_empty_turns_returns_empty_even_with_prev_context():
    # An empty conversation has nothing to summarize — the single-turn path stays empty.
    llm = _PromptRecordingLLM(responses=["x"])
    out = build_working_context(prev_context="stale prior state", recent_turns=[], llm=llm)
    assert out == ""
    assert llm.complete_calls == 0


def test_build_working_context_fails_open_to_prev_context_on_llm_error():
    llm = _BoomLLM(responses=[])
    out = build_working_context(
        prev_context="last known good scratchpad",
        recent_turns=[("user", "What about it?")],
        llm=llm,
    )
    assert out == "last known good scratchpad"


def test_build_working_context_fails_open_to_empty_when_no_prev_context():
    llm = _BoomLLM(responses=[])
    out = build_working_context(prev_context="", recent_turns=[("user", "hi")], llm=llm)
    assert out == ""


# ---------------------------------------------------------------------------
# summarize_thread_title (one-time chat-history sidebar labels)
# ---------------------------------------------------------------------------

def test_summarize_thread_title_returns_llm_title():
    llm = _PromptRecordingLLM(responses=["Pricing tiers for Acme"])
    out = summarize_thread_title("What are Acme's pricing tiers?", "Acme has three tiers…", llm)
    assert out == "Pricing tiers for Acme"
    assert len(out) <= 60
    assert llm.complete_calls == 1
    # The (q,a) both reach the model; the answer is clipped, but the opening is present.
    assert "What are Acme's pricing tiers?" in llm.last_prompt
    assert "Acme has three tiers" in llm.last_prompt


def test_summarize_thread_title_hard_truncates_to_60_chars():
    llm = FakeLLM(responses=["Z" * 200])
    out = summarize_thread_title("q", "a", llm)
    assert len(out) == 60
    assert out == "Z" * 60


def test_summarize_thread_title_strips_quotes_and_trailing_punctuation():
    llm = FakeLLM(responses=['"CRDT conflict resolution."'])
    out = summarize_thread_title("How do CRDTs resolve conflicts?", "They use…", llm)
    assert out == "CRDT conflict resolution"


def test_summarize_thread_title_only_feeds_answer_opening_to_the_model():
    llm = _PromptRecordingLLM(responses=["A title"])
    long_answer = "HEAD_OF_ANSWER " + ("x" * 2000) + " TAIL_OF_ANSWER"
    summarize_thread_title("What is X?", long_answer, llm)
    assert "HEAD_OF_ANSWER" in llm.last_prompt
    # Beyond the ~500-char clip the tail never reaches the model (keeps the call cheap).
    assert "TAIL_OF_ANSWER" not in llm.last_prompt


def test_summarize_thread_title_empty_question_returns_empty_no_llm_call():
    llm = _PromptRecordingLLM(responses=["should-not-be-used"])
    assert summarize_thread_title("", "an answer", llm) == ""
    assert summarize_thread_title("   ", "an answer", llm) == ""
    assert llm.complete_calls == 0


def test_summarize_thread_title_empty_answer_returns_empty_no_llm_call():
    llm = _PromptRecordingLLM(responses=["should-not-be-used"])
    assert summarize_thread_title("a question", "", llm) == ""
    assert summarize_thread_title("a question", "   ", llm) == ""
    assert llm.complete_calls == 0


def test_summarize_thread_title_fails_open_to_empty_on_llm_error():
    # Fail-open: any LLM error → "" (never raises); the caller keeps the provisional title.
    llm = _BoomLLM(responses=[])
    assert summarize_thread_title("a question", "an answer", llm) == ""


# ---------------------------------------------------------------------------
# frame_question
# ---------------------------------------------------------------------------

def test_frame_question_without_context_returns_question_unchanged():
    q = "What was Acme's 2020 revenue?"
    assert frame_question(q, "") == q  # byte-identical single-turn path


def test_frame_question_with_context_includes_question_and_context_marked_reference_only():
    q = "And what about the year after?"
    wc = "Current focus: Acme revenue. 'it' = Acme."
    out = frame_question(q, wc)
    assert q in out
    assert wc in out
    # It must be explicit that the prior context is for reference-resolution only, not source material.
    lowered = out.lower()
    assert "resolv" in lowered  # "resolving references"
    assert "do not treat as source material" in lowered or "not treat as source" in lowered


# ---------------------------------------------------------------------------
# GROUNDING FIREWALL — the load-bearing invariant
# ---------------------------------------------------------------------------

def test_firewall_working_context_never_enters_the_citable_context_block():
    """The intended usage: frame_question feeds the QUESTION slot; the retrieved brain context
    feeds the CONTEXT slot. The working-context text must appear ONLY in the question portion and
    NEVER inside the numbered/citable --- CONTEXT --- block."""
    q = "What about it?"
    wc = "FORBIDDEN_IN_CONTEXT: prior turn discussed Acme's revenue."
    retrieved = "[1] Acme earned $5M in fiscal 2020."
    ctx = ContextBlock(text=retrieved)

    prompt = build_answer_prompt(question=frame_question(q, wc), context=ctx)

    # The retrieved brain context is byte-identical — unpolluted by the scratchpad.
    context_section = prompt.split("--- CONTEXT ---", 1)[1].split("--- END CONTEXT ---", 1)[0]
    assert retrieved in context_section
    assert wc not in context_section
    assert "FORBIDDEN_IN_CONTEXT" not in context_section

    # The working context lives only in the question portion (before the context block).
    question_section = prompt.split("--- CONTEXT ---", 1)[0]
    assert wc in question_section
    assert q in question_section
