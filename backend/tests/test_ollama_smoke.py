"""Live Ollama smoke test — GATED, opt-in, lean. Proves the real local-hosting path works.

WHAT IT PROVES (against a REAL Ollama server — the `fake` provider + unit tests are green while
the real litellm/Ollama path can break):
  1. The earned-status probe (`validate_provider` → `_probe_ollama`, a real `GET /api/tags`)
     reports the server reachable AND returns its live model list.
  2. A real chat completion round-trips through LiteLLMProvider against Ollama (`ollama_chat/…`).
  3. A real embedding round-trips (`ollama/…`) and returns a non-empty vector.
That triad is the whole local-hosting contract: reachability discovery + inference + embeddings.

WHY GATED (not in the normal suite): it needs a running Ollama the CI box doesn't have. It skips
cleanly unless BOTH:
  * ``RUN_OLLAMA_SMOKE=1`` (opt-in, mirrors the RUN_INTEGRATION idiom), and
  * ``STOA_OLLAMA_SMOKE_URL`` points at a reachable Ollama (e.g. http://localhost:11434, or a
    remote/cloud box — the SSRF guard ALLOWS loopback + RFC1918, blocks only metadata).
Optional: ``STOA_OLLAMA_SMOKE_CHAT`` / ``STOA_OLLAMA_SMOKE_EMBED`` override the model ids
(defaults below are small + widely available; pull them first with `ollama pull`).

HOW TO RUN:
    ollama pull qwen2.5:3b && ollama pull nomic-embed-text        # once, on the Ollama host
    RUN_OLLAMA_SMOKE=1 STOA_OLLAMA_SMOKE_URL=http://localhost:11434 \
        uv run pytest tests/test_ollama_smoke.py -v
  Against a remote/cloud Ollama, set STOA_OLLAMA_SMOKE_URL=http://<host>:11434.

WHEN TO RE-RUN (touch-what-it-tests):
  RE-RUN on any change to:
    * the LiteLLM provider seam / auth dispatch — backend/stoa/providers/llm.py
    * the provider-validation probe — backend/stoa/providers/validate.py (the /api/tags path)
    * provider model resolution / DEFAULTS — backend/stoa/providers/models.py
    * anything local-hosting / Ollama-specific (base-url handling, the ollama_chat/ vs ollama/
      prefix split, the SSRF guard's allow/deny of a target)
  SKIP (say so explicitly) for changes that can't affect the real Ollama path: docs, unrelated
  frontend, retrieval/ingest logic that doesn't touch the provider seam, non-Ollama providers.

FIELD NOTE (learned via cloud e2e): Ollama's CPU build crashes on Intel Sapphire-Rapids
(`c7i`) — a `libggml-cpu-sapphirerapids.so` general-protection-fault; every model fails to load.
Use Graviton (ARM) or a non-SPR family when hosting Ollama on EC2 for this smoke test. That's an
Ollama/hardware quirk, NOT a stoa bug.
"""
from __future__ import annotations

import os

import pytest

from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task
from stoa.providers.validate import validate_provider

_URL = os.environ.get("STOA_OLLAMA_SMOKE_URL", "")
_CHAT = os.environ.get("STOA_OLLAMA_SMOKE_CHAT", "ollama_chat/qwen2.5:3b")
_EMBED = os.environ.get("STOA_OLLAMA_SMOKE_EMBED", "ollama/nomic-embed-text")

# Skip the whole module unless opt-in AND a target URL is supplied. Keeps it out of normal CI.
pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_OLLAMA_SMOKE") != "1" or not _URL,
    reason="live Ollama smoke; set RUN_OLLAMA_SMOKE=1 and STOA_OLLAMA_SMOKE_URL=http://host:11434",
)


def _provider(model: str) -> LiteLLMProvider:
    """A LiteLLMProvider wired to the smoke Ollama URL, with every task mapped to `model` so
    complete()/embed() hit exactly the model under test."""
    cfg = ModelConfig(models={t: model for t in Task}, ollama_base_url=_URL)
    return LiteLLMProvider(cfg)


def test_ollama_probe_reports_reachable_with_live_models():
    """The real GET /api/tags probe reports connected + enumerates the installed models."""
    ok, msg, models = validate_provider(
        provider="ollama", model=_CHAT, mode="chat", creds={"ollama_base_url": _URL})
    assert ok is True, f"probe failed against {_URL}: {msg}"
    # models is the live list from /api/tags; a reachable server returns a (possibly empty) list.
    assert models is not None, "reachable Ollama must return a model list (even if empty)"
    assert "available" in msg.lower() or "reachable" in msg.lower()


def test_ollama_chat_completion_roundtrips():
    """A real chat completion returns non-empty text through the ollama_chat/ path."""
    out = _provider(_CHAT).complete("Reply with exactly the word: pong")
    assert isinstance(out, str) and out.strip(), "empty completion from Ollama"


def test_ollama_embedding_roundtrips():
    """A real embedding returns a non-empty numeric vector through the ollama/ path."""
    vec = _provider(_EMBED).embed("stoa ollama smoke test")
    assert isinstance(vec, list) and len(vec) > 0, "empty embedding from Ollama"
    assert all(isinstance(x, (int, float)) for x in vec[:8]), "embedding is not numeric"
