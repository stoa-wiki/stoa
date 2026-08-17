"""Test Task.CONTEXTUALIZE addition: enum member, defaults, and resolver integration."""
from stoa.config import Settings
from stoa.providers.models import Task, resolve_model_config, DEFAULTS


def test_contextualize_task_exists_and_defaults_to_cheap_tier():
    """Task.CONTEXTUALIZE exists and each provider defaults to its DESCRIBE model."""
    assert Task.CONTEXTUALIZE.value == "contextualize"
    for provider in ("bedrock", "openai", "anthropic", "google", "ollama"):
        assert DEFAULTS[provider][Task.CONTEXTUALIZE] == DEFAULTS[provider][Task.DESCRIBE]


def test_resolver_populates_contextualize():
    """resolve_model_config includes CONTEXTUALIZE in the resolved map."""
    cfg = resolve_model_config(Settings(llm_provider="bedrock"))
    assert cfg.model_for(Task.CONTEXTUALIZE) == DEFAULTS["bedrock"][Task.DESCRIBE]
