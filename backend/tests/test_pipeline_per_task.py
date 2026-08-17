"""The pipeline routes each LLM stage through llm.for_task(<task>), so a multi-model provider
runs the right model per stage and the activity panel's 'via <model>' detail is accurate.
A recording provider records the (op, task) of every call ingest() makes."""
from stoa.providers.llm import LLMProvider
from stoa.providers.models import Task


class RecordingLLM(LLMProvider):
    """Records (op, task) per call. for_task returns a bound copy; the default ABC behavior
    (no for_task) would record task=None, which is what the pipeline does BEFORE this task."""

    def __init__(self, calls, task=None):
        self.calls = calls
        self._task = task

    def for_task(self, task):
        return RecordingLLM(self.calls, task)

    def stream(self, prompt):
        self.calls.append(("stream", self._task))
        yield "ok"

    def complete(self, prompt):
        self.calls.append(("complete", self._task))
        return "{}"

    def complete_structured(self, prompt, *, schema=None, tool_name=None):
        # describe_source now calls complete_structured first; record it through the same
        # path the test asserts on, and return a valid result so no text-completion fallback fires.
        self.calls.append(("complete", self._task))
        return {"description": "d", "genre": "other"}

    def embed(self, text):
        self.calls.append(("embed", self._task))
        return [0.0]

    @property
    def inference_model_id(self):
        return f"model-{self._task.value if self._task else 'chat'}"

    @property
    def embedding_model_id(self):
        return "model-embed"


def test_describe_call_is_bound_to_the_describe_task():
    """describe_source must be handed a provider already bound to Task.DESCRIBE — so the call it
    makes records ('complete', Task.DESCRIBE), not ('complete', None)."""
    from stoa.ingest.describe import describe_source
    calls = []
    bound = RecordingLLM(calls).for_task(Task.DESCRIBE)
    describe_source(bound, "some markdown", brain_description="",
                    known_entities=[], filename="f.md", max_chars=4000)
    assert calls == [("complete", Task.DESCRIBE)]
    assert ("complete", None) not in calls
