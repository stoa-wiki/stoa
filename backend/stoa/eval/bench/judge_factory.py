"""Different-family judge factory for stoa's additive eval benchmark.

An LLM judge that shares the answerer's model family exhibits *self-preference bias*: a
model over-scores answers written by its own family, silently inflating the benchmark. To
defeat that, the benchmark's answerer is a Claude model while the JUDGE is pointed at a
DIFFERENT family (Amazon Nova) — an independent grader, distinct from the thing it grades.

This factory builds a :class:`~stoa.eval.judge.Judge` whose underlying provider's CHAT-tier
``.complete()`` is re-pointed to ``judge_model`` via the existing provider override seam
(``with_task_overrides`` + ``for_task``). Additive-only: it reuses that seam and the owned
``Judge``, and modifies no retrieval/ingest/provider/model/config code (import-isolated —
importing this module drags in neither ``stoa.retrieval`` nor ``stoa.ingest``).
"""
from __future__ import annotations

from stoa.eval.judge import Judge
from stoa.providers.llm import LLMProvider
from stoa.providers.models import Task


def build_judge(llm: LLMProvider, cache_dir: str, *, judge_model: str) -> Judge:
    """Build a :class:`Judge` that grades with a DIFFERENT model family than the answerer.

    Re-points ``llm``'s CHAT tier to ``judge_model``
    (``llm.with_task_overrides({Task.CHAT: judge_model}).for_task(Task.CHAT)``) and wraps the
    result in a ``Judge``. The override seam returns a *copy* of the provider, so the caller's
    answerer provider is left unchanged — it keeps answering as its own (Claude) model.

    :param llm: the answerer's provider (e.g. a Claude-family ``LiteLLMProvider``). Not
        mutated; a re-pointed copy backs the judge.
    :param cache_dir: on-disk verdict-cache directory for the ``Judge``.
    :param judge_model: the litellm model id to grade with. To defeat LLM-judge
        self-preference bias, pass a NON-Claude family for a Claude answerer — e.g. an Amazon
        Nova id like ``"bedrock/amazon.nova-premier-v1:0"``. The ``Judge`` folds this model id
        into its verdict-cache key, so verdicts from different judge models never collide.
    """
    judge_llm = llm.with_task_overrides({Task.CHAT: judge_model}).for_task(Task.CHAT)
    return Judge(judge_llm, cache_dir)
