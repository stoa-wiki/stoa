"""BrainEmbedder is the one place every brain-scoped embed goes through: it binds the brain's
pinned model, skips empty text, lazily stamps brain.embed_dim on first embed, and refuses a
vector whose dimension doesn't match the brain (so a stray wrong-dim vector never reaches pgvector
as a raw error)."""
import pytest

from stoa.models import Brain
from stoa.providers.embedder import BrainEmbedder
from stoa.providers.errors import ProviderConfigError


class _LLM:
    """Minimal provider double: records the embedder model it was bound to; embeds to a fixed dim."""
    def __init__(self, dim=1024):
        self._dim = dim
        self.bound_to = "(default)"
    def for_embedder(self, model_id):
        self.bound_to = model_id
        return self
    def embed(self, text):
        return [0.0] * self._dim
    @property
    def embedding_model_id(self):
        return self.bound_to or "(default)"


def test_binds_the_brains_pinned_model():
    brain = Brain(name="b", embed_model_id="openai/text-embedding-3-small", embed_dim=1536)
    llm = _LLM(dim=1536)
    BrainEmbedder(llm, brain).embed("hello")
    assert llm.bound_to == "openai/text-embedding-3-small"


def test_empty_text_returns_none_without_calling_embed():
    brain = Brain(name="b", embed_model_id="x", embed_dim=1024)
    assert BrainEmbedder(_LLM(), brain).embed("   ") is None


def test_lazily_stamps_dim_when_brain_dim_is_none():
    brain = Brain(name="b", embed_model_id="ollama/bge-m3", embed_dim=None)
    vec = BrainEmbedder(_LLM(dim=1024), brain).embed("hello")
    assert len(vec) == 1024
    assert brain.embed_dim == 1024  # stamped


def test_dimension_mismatch_raises_actionable_config_error():
    brain = Brain(name="b", embed_model_id="bedrock/amazon.titan-embed-text-v2:0", embed_dim=1024)
    llm = _LLM(dim=1536)  # model now returns the wrong dimension
    with pytest.raises(ProviderConfigError) as exc:
        BrainEmbedder(llm, brain).embed("hello")
    msg = str(exc.value).lower()
    assert "1024" in msg and "1536" in msg and "re-embed" in msg
