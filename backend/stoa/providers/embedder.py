"""BrainEmbedder — the single chokepoint for every embedding stored against a brain.

A brain pins its embedder (brain.embed_model_id / embed_dim). This wrapper binds the provider to
that model, skips empty text, lazily stamps the dimension on first embed (some local embedders
aren't catalogued, so the dimension is learned on first use), and refuses a vector whose dimension
doesn't match the brain — turning what would otherwise be a raw pgvector dimension error into an
actionable ProviderConfigError. Construct once per brain-scoped operation and reuse for every row.
"""
from __future__ import annotations

from stoa.models import Brain
from stoa.providers.errors import ProviderConfigError
from stoa.providers.llm import LLMProvider


class BrainEmbedder:
    def __init__(self, llm: LLMProvider, brain: Brain):
        self._brain = brain
        # Bind the provider to the brain's pinned model (None => provider default, e.g. FakeLLM).
        self._llm = llm.for_embedder(brain.embed_model_id or None)

    @property
    def model_id(self) -> str:
        return self._brain.embed_model_id or self._llm.embedding_model_id

    def embed(self, text: str) -> list[float] | None:
        """Embed under the brain's model, or None for empty/whitespace text (real embedders reject
        empty input). Stamps brain.embed_dim on the first vector; thereafter enforces it."""
        text = (text or "").strip()
        if not text:
            return None
        vec = self._llm.embed(text)
        if self._brain.embed_dim is None:
            self._brain.embed_dim = len(vec)
        elif len(vec) != self._brain.embed_dim:
            raise ProviderConfigError(
                f"Embedder '{self.model_id}' returned a {len(vec)}-dimension vector but brain "
                f"'{self._brain.name}' is pinned to {self._brain.embed_dim} dimensions. Pick the "
                f"matching embedder, or re-embed the brain to switch models.")
        return vec
