"""Every embed the commit pipeline performs goes through the brain's pinned embedder — proven by
binding a brain to a non-default embedder id and asserting the provider was bound to it."""
from stoa.providers.llm import LLMProvider


class _RecordingLLM(LLMProvider):
    """Records which embedder model id embed() was bound to. for_task/for_embedder return bound
    copies; embed() yields a fixed 8-dim vector."""
    def __init__(self, bound_calls, embed_model=None):
        self.bound_calls = bound_calls
        self._embed_model = embed_model
    def for_task(self, task):
        return self  # inference model irrelevant to this test
    def for_embedder(self, model_id):
        return _RecordingLLM(self.bound_calls, model_id)
    def stream(self, prompt):
        yield "{}"
    def complete(self, prompt):
        return "{}"
    def embed(self, text):
        self.bound_calls.append(self._embed_model)
        return [0.1] * 8
    @property
    def inference_model_id(self):
        return "rec-infer"
    @property
    def embedding_model_id(self):
        return self._embed_model or "rec-default-embed"


def test_commit_embeds_through_brain_pinned_model(db_session):
    """Drive a minimal commit and assert every embed was bound to the brain's pinned model."""
    from stoa.config import Settings
    from stoa.repository import create_brain
    from stoa.ingest.pipeline import _commit
    from stoa.ingest.schemas import WritePlan, ChunkText
    from stoa.models import Source

    brain = create_brain(db_session, name="b",
                         embed_model_id="ollama/bge-m3", embed_dim=8)
    db_session.flush()
    src = Source(brain_id=brain.id, title="t", storage_uri="mem://x", status="review")
    db_session.add(src); db_session.flush()

    calls: list = []
    llm = _RecordingLLM(calls)
    plan = WritePlan(nodes=[], edges=[], claims=[])  # empty graph → still embeds chunks
    _commit(db_session, Settings(_env_file=None), llm, brain.id, src,
            [ChunkText(text="hello world", ordinal=0)], plan, page_drafts=[])
    assert calls, "expected at least one embed call"
    assert set(calls) == {"ollama/bge-m3"}, f"all embeds must use the brain model; got {set(calls)}"
