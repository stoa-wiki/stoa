"""Red-team fix: the provider re-scoping methods (for_task / for_embedder /
with_task_overrides) MUST preserve the concrete provider TYPE and its instance state.

A per-tenant provider is a SUBCLASS of LiteLLMProvider that carries tenant/
identity/cap state and stamps it onto every UsageRecord / gates spend (the design invariant: "attribution rides
the provider INSTANCE, not a contextvar"). The engine re-scopes the provider on EVERY ingest stage and
inside every retrieval partition. If a rebind rebuilt the BASE class, the subclass — and its
tenant/cap — would be silently stripped before it ever reached a dispatch method, defeating the seam.

This test fails on the old `return LiteLLMProvider(...)` and passes on the `copy.copy`-based `_rebind`.
"""
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task


class _TenantProvider(LiteLLMProvider):
    """Stand-in for a per-tenant provider: a subclass carrying extra state
    (the tenant it bills to) that the engine must not strip when it re-scopes the provider."""
    def __init__(self, config, task=Task.CHAT, embed_override=None, *, tenant_id=None):
        super().__init__(config, task, embed_override)
        self.tenant_id = tenant_id


def _tenant_provider() -> _TenantProvider:
    cfg = ModelConfig(models={Task.CHAT: "openai/gpt-x", Task.EMBED: "openai/embed-x"})
    return _TenantProvider(cfg, tenant_id="acme")


def test_for_task_preserves_subclass_and_state():
    p = _tenant_provider().for_task(Task.EXTRACT)
    assert type(p) is _TenantProvider          # not stripped to the base class
    assert p.tenant_id == "acme"               # subclass state survives
    assert p._task is Task.EXTRACT             # re-scoped correctly


def test_for_embedder_preserves_subclass_and_state():
    p = _tenant_provider().for_embedder("openai/embed-other")
    assert type(p) is _TenantProvider
    assert p.tenant_id == "acme"
    assert p._embed_override == "openai/embed-other"


def test_with_task_overrides_preserves_subclass_and_state():
    p = _tenant_provider().with_task_overrides({Task.CHAT: "anthropic/claude-x"})
    assert type(p) is _TenantProvider
    assert p.tenant_id == "acme"
    assert p._config.models[Task.CHAT] == "anthropic/claude-x"


def test_rebind_does_not_mutate_the_original():
    orig = _tenant_provider()
    _ = orig.for_task(Task.EXTRACT)
    assert orig._task is Task.CHAT             # copy, not in-place mutation


def test_base_class_rebind_still_returns_base_class():
    cfg = ModelConfig(models={Task.CHAT: "openai/gpt-x", Task.EMBED: "openai/embed-x"})
    base = LiteLLMProvider(cfg)
    p = base.for_task(Task.EXTRACT)
    assert type(p) is LiteLLMProvider
    assert p._task is Task.EXTRACT
