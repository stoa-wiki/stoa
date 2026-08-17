"""The per-brain CHAT inference override reaches synthesis: answer() must run the brain's overridden
chat model for the generated answer (not the instance default). Proven with a recording provider that
records which model its stream() (CHAT) ran under."""
import uuid

from stoa.providers.llm import LLMProvider
from stoa.providers.models import Task
from stoa.retrieval.pipeline import answer


class _RecordingLLM(LLMProvider):
    def __init__(self, calls, models=None, task=Task.CHAT, embed_model=None):
        self.calls = calls
        self._models = models or {}
        self._task = task
        self._embed_model = embed_model
    def with_task_overrides(self, overrides):
        return _RecordingLLM(self.calls, {**self._models, **overrides}, self._task, self._embed_model)
    def for_task(self, task):
        return _RecordingLLM(self.calls, self._models, task, self._embed_model)
    def for_embedder(self, m):
        return _RecordingLLM(self.calls, self._models, self._task, m)
    def stream(self, p):
        self.calls.append(("stream", self._models.get(Task.CHAT, "base-chat")))
        yield "answer"
    def complete(self, p):
        return "answer"
    def embed(self, t):
        return [0.0] * 8
    @property
    def inference_model_id(self):
        return self._models.get(self._task, "base")
    @property
    def embedding_model_id(self):
        return self._embed_model or "embed"


def test_answer_uses_brain_chat_override(db_session):
    from stoa.config import Settings
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="b", embed_model_id="fake-embedding", embed_dim=None)
    brain.task_model_overrides = {"chat": "openai/gpt-5.5"}
    db_session.flush()

    calls: list = []
    answer(session=db_session, settings=Settings(_env_file=None),
           llm=_RecordingLLM(calls), brain_ids=[brain.id], question="hi")
    stream_calls = [c for c in calls if c[0] == "stream"]
    assert stream_calls, "synthesis stream was never called"
    assert stream_calls[0][1] == "openai/gpt-5.5", \
        f"synthesis must use the brain's chat override, got {stream_calls[0][1]}"


def test_answer_no_override_uses_base_chat(db_session):
    from stoa.config import Settings
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="b", embed_model_id="fake-embedding", embed_dim=None)
    db_session.flush()  # no overrides
    calls: list = []
    answer(session=db_session, settings=Settings(_env_file=None),
           llm=_RecordingLLM(calls), brain_ids=[brain.id], question="hi")
    stream_calls = [c for c in calls if c[0] == "stream"]
    assert stream_calls and stream_calls[0][1] == "base-chat"  # unchanged for no-override brain
