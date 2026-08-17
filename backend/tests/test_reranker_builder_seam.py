"""The INERT engine reranker-builder seam + the two overridable HostedReranker attribution
hooks. Both are additive, no-op-default, and byte-identical single-user.

WHY (managed context, documented for legibility): a hosted reranker is BILLABLE, and today
`HostedReranker.rerank` reaches the spend-gate / usage-meter with `tenant_id=None` (it knows only the
task). The managed edition needs an injection point to (a) build a tenant-stamping reranker per
partition and (b) stamp the owning tenant into the reranker's spend/usage — WITHOUT editing the engine.
These tests pin the seam's INERT default: with nothing installed the engine behaves EXACTLY as before.
"""
from __future__ import annotations

import pytest

from stoa.api.spend import SpendContext
from stoa.config import Settings
from stoa.eval.usage import UsageRecord
from stoa.providers.reranker import (
    FakeReranker,
    HostedReranker,
    LocalReranker,
    build_reranker_for,
    set_reranker_builder,
)
from stoa.retrieval.schemas import SeedHit


def _hits(n):
    return [SeedHit(kind="chunk", ref_id=str(i), brain_id="b", text=f"t{i}", score=0.0)
            for i in range(n)]


@pytest.fixture(autouse=True)
def _clear_builder():
    """No reranker builder installed is the OSS default; guarantee it before + after every test so a
    leaked builder can't corrupt another test (mirrors the spend-gate/usage-sink teardown discipline)."""
    set_reranker_builder(None)
    try:
        yield
    finally:
        set_reranker_builder(None)


# ---------------------------------------------------------------------------------------------------
# The builder seam: default (no builder installed) is byte-identical to build_reranker (session ignored).
# ---------------------------------------------------------------------------------------------------

def test_build_reranker_for_default_matches_build_reranker_dispatch():
    """With NO builder installed, build_reranker_for(model, settings, session) resolves the SAME
    backend as the old get_reranker/build_reranker dispatch — and the `session` arg is IGNORED by the
    default (a sentinel session changes nothing). This is the byte-identical single-user proof."""
    real = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2")
    fake = Settings(_env_file=None, llm_provider="fake")
    sentinel = object()  # a stand-in "session" — the default builder must ignore it

    assert build_reranker_for("", real, sentinel) is None                 # off
    assert build_reranker_for(None, real, sentinel) is None               # off
    assert isinstance(build_reranker_for("anything", fake, sentinel), FakeReranker)
    assert isinstance(build_reranker_for("local/ms-marco", real, sentinel), LocalReranker)
    assert isinstance(build_reranker_for("local", real, sentinel), LocalReranker)
    assert isinstance(build_reranker_for("bedrock/rerank", real, sentinel), HostedReranker)
    # Unknown prefix still falls through to hosted (litellm validates) — byte-identical to build_reranker.
    assert isinstance(build_reranker_for("mystery/x", real, sentinel), HostedReranker)


def test_build_reranker_for_default_ignores_session_none():
    """A None session is fine for the default builder (the OSS/self-host path never passes a real one
    that matters) — session-awareness is entirely the installed builder's concern."""
    real = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2")
    assert isinstance(build_reranker_for("bedrock/rerank", real, None), HostedReranker)


def test_set_reranker_builder_installs_and_clears():
    """An installed builder is consulted by build_reranker_for with (model_id, settings, session);
    clearing (None) restores the byte-identical default."""
    real = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2")
    sentinel_reranker = FakeReranker()
    seen = {}

    def _builder(model_id, settings, session):
        seen["args"] = (model_id, settings, session)
        return sentinel_reranker

    set_reranker_builder(_builder)
    sess = object()
    out = build_reranker_for("bedrock/rerank", real, sess)
    assert out is sentinel_reranker, "an installed builder must be used verbatim"
    assert seen["args"] == ("bedrock/rerank", real, sess), "the builder gets (model_id, settings, session)"

    set_reranker_builder(None)
    # Cleared → byte-identical default resolution again.
    assert isinstance(build_reranker_for("bedrock/rerank", real, sess), HostedReranker)


# ---------------------------------------------------------------------------------------------------
# The two HostedReranker attribution HOOKS: defaults are today's exact tenant_id=None values.
# ---------------------------------------------------------------------------------------------------

def test_hosted_reranker_spend_context_hook_default_is_tenant_none():
    """_spend_context(docs) defaults to today's exact SpendContext: identity/tenant/projected None,
    task='rerank'. (Overridable so the managed edition can stamp a tenant — proven in the managed suite.)"""
    hosted = HostedReranker("cohere/rerank-english-v3.0", Settings(_env_file=None))
    ctx = hosted._spend_context(_hits(3))
    assert isinstance(ctx, SpendContext)
    assert ctx.identity_id is None
    assert ctx.tenant_id is None
    assert ctx.task == "rerank"
    assert ctx.projected_cost is None


def test_hosted_reranker_usage_record_hook_default_is_tenant_none_doc_count():
    """_usage_record(docs, model_id) defaults to today's exact UsageRecord: task='rerank',
    input_tokens = doc count (the rerank cost driver), output_tokens 0, model_id stamped, tenant None."""
    hosted = HostedReranker("cohere/rerank-english-v3.0", Settings(_env_file=None))
    rec = hosted._usage_record(_hits(4), "cohere/rerank-english-v3.0")
    assert isinstance(rec, UsageRecord)
    assert rec.task == "rerank"
    assert rec.input_tokens == 4
    assert rec.output_tokens == 0
    assert rec.model_id == "cohere/rerank-english-v3.0"
    assert rec.tenant_id is None


# ---------------------------------------------------------------------------------------------------
# rerank() ROUTES through the hooks — an override changes the attribution the gate/meter see.
# ---------------------------------------------------------------------------------------------------

def test_rerank_uses_the_spend_context_hook(monkeypatch):
    """rerank() must call _spend_context (not a hard-coded SpendContext), so a subclass overriding it
    changes exactly what the pre-call spend-gate sees. Proven with a subclass that stamps a fake tenant
    and a recording gate."""
    import uuid

    from stoa.api.spend import SpendExceeded, set_spend_gate
    from stoa.providers import reranker as rr

    TENANT = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")

    class Stamped(HostedReranker):
        def _spend_context(self, docs):
            return SpendContext(identity_id=None, tenant_id=TENANT, task="rerank", projected_cost=None)

    recorded: list[SpendContext] = []

    def _gate(ctx):
        recorded.append(ctx)
        raise SpendExceeded("deny")

    # litellm must never be reached (the gate denies first).
    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: (_ for _ in ()).throw(AssertionError("litellm reached")))
    set_spend_gate(_gate)
    try:
        with pytest.raises(SpendExceeded):
            Stamped("cohere/rerank-english-v3.0", Settings(_env_file=None)).rerank("q", _hits(3), top_n=2)
    finally:
        set_spend_gate(None)
    assert recorded and recorded[0].tenant_id == TENANT, (
        "rerank() must route the pre-call gate through _spend_context (subclass-overridable)")


def test_rerank_uses_the_usage_record_hook(monkeypatch):
    """rerank() must emit its post-call UsageRecord via _usage_record, so a subclass stamping the
    tenant changes what the usage sink receives."""
    import uuid

    from stoa.eval.usage import UsageRecord, set_usage_sink
    from stoa.providers import reranker as rr

    TENANT = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")

    class Stamped(HostedReranker):
        def _usage_record(self, docs, model_id):
            return UsageRecord(task="rerank", input_tokens=len(docs), output_tokens=0,
                               model_id=model_id, tenant_id=TENANT)

    monkeypatch.setattr(rr.litellm, "rerank",
                        lambda **kw: {"results": [{"index": 0, "relevance_score": 0.9},
                                                  {"index": 1, "relevance_score": 0.5}]})
    records: list[UsageRecord] = []
    set_usage_sink(records.append)
    try:
        Stamped("cohere/rerank-english-v3.0", Settings(_env_file=None)).rerank("q", _hits(2), top_n=2)
    finally:
        set_usage_sink(None)
    assert len(records) == 1 and records[0].tenant_id == TENANT, (
        "rerank() must route the post-call usage record through _usage_record (subclass-overridable)")
