"""Apply a brain's sparse per-task inference overrides to a provider. One job, one helper — called
at the pipeline/retrieval entry points where the brain is known. The embedder is NOT handled here
(it's pinned per-brain via BrainEmbedder); this is inference tasks only."""
from __future__ import annotations

from stoa.models import Brain
from stoa.providers.llm import LLMProvider
from stoa.providers.models import Task


def brain_scoped_llm(llm: LLMProvider, brain: Brain) -> LLMProvider:
    raw = brain.task_model_overrides or {}
    if not raw:
        return llm
    overrides: dict[Task, str] = {}
    for key, model in raw.items():
        try:
            task = Task(key)
        except ValueError:
            continue  # ignore unknown keys defensively
        if task is not Task.EMBED and model:
            overrides[task] = model
    return llm.with_task_overrides(overrides) if overrides else llm
