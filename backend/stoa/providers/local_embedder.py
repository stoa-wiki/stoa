"""Local embedder seam: a bundled, free, offline, CPU-only ONNX embedder via `fastembed`
(Qdrant's no-PyTorch ONNX runtime). The symmetric twin of the FlashRank `LocalReranker` — the
`fastembed` dep is OPTIONAL and imported LAZILY, so core stoa never imports it; a missing dep raises
a friendly, actionable `ProviderConfigError` naming the extra to install.

Why this exists: Anthropic ships no embeddings API, so a user who picks `anthropic` with no AWS
region and no local Ollama can't embed at all (the onboarding cliff). This gives them a $0, offline,
on-par-with-OpenAI-3-small default that runs on their own CPU — NOT stoa-sponsored inference (the
compute is the user's machine), matching the intended product model.

Dispatch is by the `local/<name>` model-id prefix, exactly like the reranker. The `<name>` is mapped
through a CURATED alias table to a HuggingFace model id — never forwarded as an arbitrary filesystem
path or URL (red-team-lite: a hostile `local/../../etc/passwd` id is neutralized to its bare last
segment, and fastembed — not stoa — validates it against its supported-models set)."""
from __future__ import annotations

from stoa.providers.errors import ProviderConfigError

# The bundled default model: BAAI/bge-small-en-v1.5 — 384-dim, ~67MB ONNX, MIT license, MTEB quality
# on par with OpenAI text-embedding-3-small. Used when the id is a bare "local" / "local/" with no
# specific name.
_DEFAULT_LOCAL_EMBED_MODEL = "bge-small-en-v1.5"

# Curated alias table: the bare short name in a `local/<name>` id → the fastembed/HuggingFace model
# id fastembed actually loads. Keeping this a fixed map (not string interpolation of user input) is
# what makes the fetch path safe — only a name in this table (or one fastembed itself recognizes as a
# bare repo id) is ever passed on; no path/URL a caller supplies reaches the loader verbatim.
_MODEL_ALIASES: dict[str, str] = {
    "bge-small-en-v1.5": "BAAI/bge-small-en-v1.5",
    "bge-base-en-v1.5": "BAAI/bge-base-en-v1.5",
}


def _resolve_model_name(model_id: str) -> str:
    """Map a `local/<name>` id to the fastembed model name. Takes ONLY the bare last path segment of
    `<name>` (so a traversal string like `../../etc/passwd` collapses to `passwd`, never a path), then
    resolves it through the curated alias table. An unknown-but-clean name is forwarded as-is so a
    user can name any fastembed-supported repo id; fastembed validates it."""
    rest = model_id.split("/", 1)[1] if "/" in model_id else ""
    # Neutralize any path components: keep only the final non-empty segment (kills ".." / absolute
    # paths). A bare "local/" (empty rest) falls back to the default model.
    name = rest.rsplit("/", 1)[-1].strip() or _DEFAULT_LOCAL_EMBED_MODEL
    return _MODEL_ALIASES.get(name, name)


class LocalEmbedder:
    """A fastembed ONNX embedder bound to one `local/<name>` model id. `fastembed` is imported lazily
    and the model is built once (on first embed); a missing dep or an unloadable/offline model fetch
    raises `ProviderConfigError` with an actionable message — never a raw traceback into ingest."""

    def __init__(self, model_id: str):
        self._model_id = model_id                       # e.g. "local/bge-small-en-v1.5"
        self._model_name = _resolve_model_name(model_id)
        self._model = None                              # built lazily on first embed()

    def _get_model(self):
        if self._model is None:
            try:
                from fastembed import TextEmbedding
            except Exception as exc:  # noqa: BLE001 — missing optional dep is the expected failure
                raise ProviderConfigError(
                    "Local embeddings need the optional 'fastembed' dependency. "
                    "Install it with: pip install 'stoa[embedder-local]'") from exc
            try:
                self._model = TextEmbedding(model_name=self._model_name)
            except Exception as exc:  # noqa: BLE001 — unloadable model / offline weights fetch failure
                raise ProviderConfigError(
                    f"Could not load the local embedder model '{self._model_name}' "
                    f"(from '{self._model_id}'): {exc}. It downloads once from HuggingFace on first "
                    "use, then runs offline — check network access for the first run, or pre-cache "
                    "the model.") from exc
        return self._model

    def embed(self, text: str) -> list[float]:
        model = self._get_model()                       # lazy-load guard runs first (missing dep ->
        vectors = list(model.embed([text]))             # ProviderConfigError), then embed
        if not vectors:
            raise ProviderConfigError(
                f"Local embedder '{self._model_name}' returned no vector for the input text.")
        return [float(x) for x in vectors[0]]

    @property
    def model_id(self) -> str:
        return self._model_id


# One loaded embedder per model id, cached at module scope: BrainEmbedder constructs a fresh
# LiteLLMProvider-bound embedder per brain-scoped op and calls embed() per row, so without a cache the
# ONNX model would reload on every chunk/claim. Keyed on the full `local/<name>` id.
_LOCAL_EMBEDDER_CACHE: dict[str, LocalEmbedder] = {}


def get_local_embedder(model_id: str) -> LocalEmbedder:
    """Return a cached LocalEmbedder for `model_id`, building (but not yet loading the ONNX model) on
    first request. The model itself is still loaded lazily on the first embed()."""
    emb = _LOCAL_EMBEDDER_CACHE.get(model_id)
    if emb is None:
        emb = LocalEmbedder(model_id)
        _LOCAL_EMBEDDER_CACHE[model_id] = emb
    return emb
