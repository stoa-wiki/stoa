"""Approximate, model-aware token counting — the single chokepoint for token-sizing in stoa
(the chunker and the retrieval context-assembly budget). Wraps litellm.token_counter (already a
dependency; works OFFLINE and model-aware for Bedrock/OpenAI/Ollama).

NEVER raises: exact cross-provider token counting is impossible anyway (Anthropic ships no offline
tokenizer; counts drift ~30% across generations), so an
approximate count plus conservative sizing is the correct posture. A tokenizer miss (unknown model,
litellm quirk) falls back to the ~4-chars/token English heuristic — a sane number, never a crash.
(Empty input returns 0; the heuristic floors a sub-4-char non-empty string to 0, which is harmless
for the accumulating consumers — chunker + context budget — that sum many counts toward a threshold.)"""
from __future__ import annotations

_CHARS_PER_TOKEN = 4   # ~English heuristic; the conservative fallback when no real tokenizer applies


def _litellm_count(text: str, model_id: str) -> int:
    """Real model-aware count via litellm. Isolated so tests can force the failure path."""
    import litellm
    return litellm.token_counter(model=model_id, text=text)


def count_tokens(text: str, model_id: str | None = None) -> int:
    """Approximate token count of `text` under `model_id`. `model_id` None → the char heuristic
    directly. Any failure of the real counter → the char heuristic. Never raises."""
    if not text:
        return 0
    if model_id:
        try:
            return _litellm_count(text, model_id)
        except Exception:   # noqa: BLE001 — a tokenizer miss must degrade, not break ingest/chat
            pass
    return len(text) // _CHARS_PER_TOKEN
