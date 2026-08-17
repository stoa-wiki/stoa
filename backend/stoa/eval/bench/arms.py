"""ARMS / baselines for the honest eval benchmark (additive, engine-independent).

The benchmark measures stoa's full retrieval engine against two floors a RAG system must beat.
This module defines those arms:

  * ``naive_settings`` — the plain-vector single-shot baseline: every retrieval-time enhancement
    OFF (no hybrid/keyword rank-fusion, no PPR graph walk, no adaptive gate, no vector node-seeding,
    no graph expansion). That leaves dense-vector KNN answered in a single shot — the floor.
  * ``stoa_settings`` — the full-engine arm: every retrieval-time enhancement at its shipped default
    (the arm we expect to win).
  * ``closed_book_answer`` — synthesize an answer from the model's PRIOR KNOWLEDGE ONLY, with NO
    retrieved context. The other floor: how well the bare LLM does with no brain at all.

Both Settings helpers return a COPY (``Settings.model_copy``) — Settings is an immutable-by-contract
pydantic model, so an arm never mutates the caller's config in place.

Engine independence (a HARD invariant, enforced by tests): this module imports NOTHING from
``stoa.retrieval`` or ``stoa.ingest``, statically and transitively. The baseline definitions must be
provably decoupled from the very engine they neutrally measure, so a baseline can never accidentally
inherit engine behavior. It therefore leans only on config, the Task enum, the token counter, and the
shared usage-capture seam."""
from __future__ import annotations

from typing import TYPE_CHECKING

from stoa.config import Settings
from stoa.eval.usage import UsageRecord, UsageTotals, record_usage, usage_capture
from stoa.providers.models import Task
from stoa.tokens import count_tokens

if TYPE_CHECKING:
    # Type-only import: NOT executed at runtime, so it neither pulls the provider module's heavy
    # deps into an import of this module nor risks coupling the baselines to the engine. The `llm`
    # argument is duck-typed against LLMProvider (only .for_task/.complete/.inference_model_id used).
    from stoa.providers.llm import LLMProvider


def naive_settings(s: Settings) -> Settings:
    """Return a COPY of ``s`` configured as the plain-vector single-shot baseline.

    Every retrieval-time enhancement is turned OFF — hybrid keyword fusion, the PPR graph walk, the
    adaptive gate, vector node-seeding, and graph expansion (``retrieval_graph_depth=0``) — leaving
    dense-vector KNN answered in one shot. This is the floor the full engine must beat. The input
    ``s`` is never mutated (Settings is copied via ``model_copy``).
    """
    return s.model_copy(update={
        "retrieval_hybrid": False,
        "retrieval_ppr": False,
        "retrieval_gate": False,
        "retrieval_seed_vector": False,
        "retrieval_graph_depth": 0,
    })


def stoa_settings(s: Settings) -> Settings:
    """Return a COPY of ``s`` configured as the full-engine arm.

    Every retrieval-time enhancement is turned ON at its shipped default — hybrid fusion, PPR, the
    adaptive gate, vector node-seeding, and a single hop of graph expansion
    (``retrieval_graph_depth=1``). This is the arm the benchmark expects to win against the naive
    and closed-book floors. The input ``s`` is never mutated (Settings is copied via ``model_copy``).
    """
    return s.model_copy(update={
        "retrieval_hybrid": True,
        "retrieval_ppr": True,
        "retrieval_gate": True,
        "retrieval_seed_vector": True,
        "retrieval_graph_depth": 1,
    })


# The closed-book prompt: answer from prior knowledge, explicitly signalling NO reference material
# was provided. It carries ONLY a short instruction + the question — never a retrieved-context block.
_CLOSED_BOOK_INSTRUCTION = (
    "Answer the question below using only your own prior knowledge. "
    "No reference material has been provided.\n\nQuestion: "
)


def closed_book_answer(*, llm: "LLMProvider", question: str) -> tuple[str, UsageTotals]:
    """Answer ``question`` from the model's PRIOR KNOWLEDGE ONLY — the closed-book floor.

    No retrieval runs and no document context is assembled (there is deliberately no context
    parameter): the prompt is a short instruction plus the bare question. The answer is generated on
    the CHAT tier (``llm.for_task(Task.CHAT)``) and token usage is captured through the shared eval
    ``usage_capture`` seam, so a closed-book answer meters the same way the rest of the harness does.

    Returns ``(answer_text, totals)``. A real provider's ``complete()`` meters input+output at the
    boundary; FakeLLM (and a streaming provider under an eval capture) meters nothing, so — exactly
    as ``run.py`` counts synthesis output — the produced answer is counted deterministically into the
    meter when it went unmetered. That fills the totals on every provider without ever double-counting
    a provider that already reported real usage.

    Independent of the engine: uses no ``stoa.retrieval`` / ``stoa.ingest`` code.
    """
    prompt = f"{_CLOSED_BOOK_INSTRUCTION}{question}"
    chat_llm = llm.for_task(Task.CHAT)
    with usage_capture() as meter:
        answer = chat_llm.complete(prompt).strip()
        if meter.totals().output_tokens == 0:
            record_usage(UsageRecord(
                task=Task.CHAT.value,
                input_tokens=count_tokens(prompt, chat_llm.inference_model_id),
                output_tokens=count_tokens(answer, chat_llm.inference_model_id),
            ))
    return answer, meter.totals()
