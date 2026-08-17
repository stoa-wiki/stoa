"""The brain's inference overrides take effect: a provider scoped to a brain that overrides DESCRIBE
runs the override model for the describe stage. Proven at the smallest stage seam with a recording
provider (mirrors test_pipeline_per_task / test_pipeline_per_brain_embed)."""
from stoa.providers.llm import LLMProvider
from stoa.providers.models import Task


class _RecordingLLM(LLMProvider):
    def __init__(self, calls, models=None, task=None):
        self.calls = calls
        self._models = models or {}
        self._task = task
    def with_task_overrides(self, overrides):
        return _RecordingLLM(self.calls, {**self._models, **overrides}, self._task)
    def for_task(self, task):
        return _RecordingLLM(self.calls, self._models, task)
    def for_embedder(self, m):
        return self
    def stream(self, p):
        yield "{}"
    def complete(self, p):
        self.calls.append(("complete", self._task, self._models.get(self._task)))
        return "{}"
    def complete_structured(self, p, *, schema=None, tool_name=None):
        # describe_source calls complete_structured first; record via the same path the
        # test asserts on, and return a valid result so no text-completion fallback fires.
        self.calls.append(("complete", self._task, self._models.get(self._task)))
        return {"description": "d", "genre": "other"}
    def embed(self, t):
        return [0.0] * 8
    @property
    def inference_model_id(self):
        return self._models.get(self._task, "base")
    @property
    def embedding_model_id(self):
        return "embed"


def test_brain_scoped_llm_then_describe_uses_override(db_session):
    from stoa.repository import create_brain
    from stoa.ingest.describe import describe_source
    from stoa.ingest.brain_models import brain_scoped_llm

    brain = create_brain(db_session, name="b", embed_model_id="fake-embedding", embed_dim=None)
    brain.task_model_overrides = {"describe": "ollama_chat/qwen3:8b"}
    db_session.flush()

    calls: list = []
    scoped = brain_scoped_llm(_RecordingLLM(calls), brain)
    describe_source(scoped.for_task(Task.DESCRIBE), "md", brain_description="",
                    known_entities=[], filename="f.md", max_chars=4000)
    assert calls and calls[0] == ("complete", Task.DESCRIBE, "ollama_chat/qwen3:8b")
