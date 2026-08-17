"""brain_scoped_llm applies a brain's sparse task_model_overrides to a provider; a brain with no
overrides returns the provider unchanged. FakeLLM ignores overrides (single-model), so the helper
must be a no-op there too (no crash)."""
from stoa.ingest.brain_models import brain_scoped_llm
from stoa.models import Brain
from stoa.providers.llm import FakeLLM, LiteLLMProvider
from stoa.providers.models import ModelConfig, Task


def _cfg():
    return ModelConfig(models={t: "bedrock/x" for t in Task}, aws_region="us-west-2")


def test_applies_overrides_to_litellm_provider():
    brain = Brain(name="b", task_model_overrides={"chat": "openai/gpt-5.5"})
    out = brain_scoped_llm(LiteLLMProvider(_cfg()), brain)
    assert out.for_task(Task.CHAT).inference_model_id == "openai/gpt-5.5"


def test_no_overrides_returns_same_provider():
    brain = Brain(name="b", task_model_overrides=None)
    llm = LiteLLMProvider(_cfg())
    assert brain_scoped_llm(llm, brain) is llm


def test_embed_override_key_is_ignored():
    # the embedder is pinned via embed_model_id; an 'embed' key in overrides must NOT take effect here
    brain = Brain(name="b", task_model_overrides={"embed": "openai/text-embedding-3-small"})
    llm = LiteLLMProvider(_cfg())
    out = brain_scoped_llm(llm, brain)
    assert out.embedding_model_id == "bedrock/x"  # unchanged — embed override ignored


def test_fake_provider_is_noop():
    brain = Brain(name="b", task_model_overrides={"chat": "openai/gpt-5.5"})
    llm = FakeLLM(responses=["x"])
    assert brain_scoped_llm(llm, brain) is llm
