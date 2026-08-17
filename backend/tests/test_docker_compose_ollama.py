"""Guard the `docker compose up` + local-Ollama "just works" path at the compose layer.

Companion to test_llm_litellm.py's fallback-resolution tests: those prove the APP resolves an unset
Ollama base URL to host.docker.internal INSIDE a container; this proves the COMPOSE file makes that
alias actually resolve — Docker Desktop (macOS/Windows) provides it automatically, and the
`host.docker.internal:host-gateway` extra_host makes native Linux Docker resolve it too. Together
they mean a user who runs `docker compose up` and selects Ollama never has to set STOA_OLLAMA_BASE_URL.

Parses the compose YAML only — no Docker daemon needed, so it runs in the default suite.
"""
from pathlib import Path

import yaml

# backend/tests/ -> oss/ is two parents up from this file's parent; the compose file sits at oss/.
_COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"


def _backend_service() -> dict:
    assert _COMPOSE.is_file(), f"docker-compose.yml not found at {_COMPOSE}"
    doc = yaml.safe_load(_COMPOSE.read_text())
    return doc["services"]["backend"]


def test_backend_maps_host_docker_internal_for_the_ollama_fallback():
    """The backend service declares host.docker.internal -> host-gateway so the app's Docker-aware
    Ollama fallback (providers/llm.py::_default_ollama_base_url) actually resolves on Linux too."""
    extra_hosts = _backend_service().get("extra_hosts") or []
    assert "host.docker.internal:host-gateway" in extra_hosts, (
        "docker-compose backend must map host.docker.internal:host-gateway so `docker compose up` + "
        "Ollama reaches the host on native Linux Docker (Docker Desktop provides it automatically)."
    )


def test_compose_does_not_pin_the_ollama_base_url():
    """We deliberately do NOT inject STOA_OLLAMA_BASE_URL as a compose default: a non-empty value
    would make Ollama show as a 'configured' provider (settings_store.configured_providers keys off
    it) for every default-Bedrock user who never asked for it. The app derives the Docker-correct
    fallback itself, preserving the 'empty == not configured' invariant."""
    env = _backend_service().get("environment") or {}
    keys = env.keys() if isinstance(env, dict) else [e.split("=", 1)[0] for e in env]
    assert "STOA_OLLAMA_BASE_URL" not in keys
