"""1d(ii): a SEPARATE pre-call spend-gate at the LLM dispatch chokepoint — DISTINCT from the
resolver (which answers 'whose credentials') and from the post-call usage meter (which BILLS but
can't PREVENT). Default no-op (allows). When installed, it can REJECT before dispatch (raise
SpendExceeded, mapped to a clean HTTP error).

The gate is CAP-SUBJECT-NEUTRAL: its context carries the resolved identity/tenant + task + projected
cost, NOT a hard-coded 'collaborator' — so the SAME hook serves an OWNER capping a free
collaborator AND a paying user capping their OWN inference. Reserve→commit ledger
semantics belong to an optional deployment layer; the engine ships only the pre-call CHECK point + a byte-identical
no-op default."""
from __future__ import annotations

import pytest

from stoa.api import spend


def test_spend_gate_default_is_none_and_allows():
    """Inert out of the box: no gate installed → check_spend is a no-op that never raises."""
    assert spend._spend_gate is None
    spend.check_spend(spend.SpendContext(
        identity_id=None, tenant_id=None, task="chat", projected_cost=None))  # no-op, no raise


def test_spend_gate_can_reject():
    """An installed gate can PREVENT the call by raising SpendExceeded before dispatch."""
    def gate(ctx):
        raise spend.SpendExceeded("cap reached")

    spend.set_spend_gate(gate)
    try:
        with pytest.raises(spend.SpendExceeded):
            spend.check_spend(spend.SpendContext(
                identity_id=None, tenant_id=None, task="chat", projected_cost=None))
    finally:
        spend.set_spend_gate(None)
    assert spend._spend_gate is None


def test_spend_gate_can_allow_when_installed():
    """An installed gate that returns None (under cap) lets the call proceed — no raise."""
    calls = []
    spend.set_spend_gate(lambda ctx: calls.append(ctx))
    try:
        ctx = spend.SpendContext(identity_id=None, tenant_id=None, task="extract",
                                 projected_cost=1.5)
        spend.check_spend(ctx)  # gate returns None → allowed
        assert calls == [ctx]  # the gate saw the exact context
    finally:
        spend.set_spend_gate(None)


def test_spend_context_is_cap_subject_neutral():
    """The context has GENERIC fields (identity/tenant/task/cost), NOT a subject-specific
    'collaborator' field — so owner-caps-collaborator and user-self-caps both fit
    the same hook. This is the load-bearing design invariant."""
    ctx = spend.SpendContext(identity_id=None, tenant_id=None, task="chat", projected_cost=None)
    assert hasattr(ctx, "identity_id") and hasattr(ctx, "tenant_id") and hasattr(ctx, "task")
    assert hasattr(ctx, "projected_cost")
    assert not hasattr(ctx, "collaborator")  # not subject-specific


def test_spend_exceeded_is_not_a_provider_error():
    """SpendExceeded is a spend-limit signal, NOT a provider-call failure — it must NOT be a
    ProviderError subclass (that would map it to the generic 502 provider handler and, worse, mark
    it retryable on the ingest path). It gets its OWN clean HTTP mapping."""
    from stoa.providers.errors import ProviderError
    assert not issubclass(spend.SpendExceeded, ProviderError)
    assert issubclass(spend.SpendExceeded, Exception)


def test_spend_exceeded_is_not_recoverable():
    """The ingest retry classifier must treat a cap rejection as FATAL — retrying a call the cap
    already denied just burns attempts. (SpendExceeded isn't a ProviderError, and the classifier's
    allowlist doesn't cover it, so it falls through to fatal — this pins that.)"""
    from stoa.ingest.retry import is_recoverable
    assert is_recoverable(spend.SpendExceeded("cap reached")) is False


# --- Wire-level proof: the gate fires at the REAL LiteLLMProvider dispatch chokepoint, PRE-call ---

def _litellm_provider(task):
    """A LiteLLMProvider bound to `task` over a throwaway ModelConfig (no network is ever reached —
    the gate rejects before litellm, and we also stub litellm to explode if it somehow is)."""
    from stoa.providers.llm import LiteLLMProvider
    from stoa.providers.models import ModelConfig, Task
    cfg = ModelConfig(models={t: "openai/gpt-x" for t in Task})
    return LiteLLMProvider(cfg, task)


@pytest.mark.parametrize("method", ["stream", "complete", "complete_cached",
                                    "complete_structured", "embed"])
def test_gate_rejects_before_litellm_is_called(method, monkeypatch):
    """Every real dispatch entry consults the gate BEFORE dispatching to litellm. We stub every
    litellm entry to raise if reached, install a rejecting gate, and assert SpendExceeded surfaces
    with litellm NEVER called — proof the check is genuinely PRE-call, not post-dispatch."""
    import litellm

    from stoa.providers.llm import LiteLLMProvider  # noqa: F401 — ensure import path used above
    from stoa.providers.models import Task

    def _boom(*a, **k):  # litellm must NOT be reached once the gate rejects
        raise AssertionError("litellm was called despite a rejecting pre-call spend-gate")

    monkeypatch.setattr(litellm, "completion", _boom)
    monkeypatch.setattr(litellm, "embedding", _boom)

    task = Task.EMBED if method == "embed" else Task.CHAT
    provider = _litellm_provider(task)
    spend.set_spend_gate(lambda ctx: (_ for _ in ()).throw(spend.SpendExceeded("cap")))
    try:
        with pytest.raises(spend.SpendExceeded):
            if method == "stream":
                list(provider.stream("hi"))          # drain the generator to trigger the body
            elif method == "complete":
                provider.complete("hi")
            elif method == "complete_cached":
                provider.complete_cached(document="d", instruction="i")
            elif method == "complete_structured":
                provider.complete_structured("hi", schema={"type": "object"}, tool_name="t")
            else:
                provider.embed("hi")
    finally:
        spend.set_spend_gate(None)


def test_gate_context_carries_the_task(monkeypatch):
    """The context the engine hands the gate carries the provider's task (cap-subject-neutral
    attribution) and leaves identity/tenant None on the engine path (a downstream layer fills them)."""
    import litellm

    from stoa.providers.errors import ProviderError
    from stoa.providers.models import Task
    monkeypatch.setattr(litellm, "completion",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("unreached")))
    seen = {}
    spend.set_spend_gate(lambda ctx: seen.update(task=ctx.task, ident=ctx.identity_id,
                                                 tenant=ctx.tenant_id,
                                                 cost=ctx.projected_cost) or None)
    try:
        # The gate ALLOWS (returns None); litellm then raises and is mapped to a ProviderError — we
        # only care that the gate SAW the context first (so the ctx assertion below is the real point).
        with pytest.raises(ProviderError):
            _litellm_provider(Task.RECONCILE).complete("hi")
    finally:
        spend.set_spend_gate(None)
    assert seen == {"task": "reconcile", "ident": None, "tenant": None, "cost": None}
