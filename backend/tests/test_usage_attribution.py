"""UsageRecord carries optional default-None tenant_id/brain_id/identity_id/model_id; the
provider stamps what it knows (its model_id) onto every emitted record. Default (no downstream layer) =
attribution None → byte-identical. Attribution rides the provider INSTANCE, not a contextvar
(which resets on the raw ingest thread)."""
import uuid
from types import SimpleNamespace

import pytest

from stoa.eval.usage import UsageRecord, set_usage_sink
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task


@pytest.fixture(autouse=True)
def _reset_sink():
    # A leaked sink would corrupt every later test — always clear it, even if the test raises.
    try:
        yield
    finally:
        set_usage_sink(None)


# ---- the dataclass carries the optional attribution fields ----

def test_usage_record_has_optional_attribution_fields_defaulting_none():
    r = UsageRecord(task="chat", input_tokens=1, output_tokens=2)
    assert r.tenant_id is None and r.brain_id is None
    assert r.identity_id is None and r.model_id is None


def test_existing_positional_construction_still_valid():
    # The existing call shape (task + tokens) must remain valid — new fields are optional trailing.
    r = UsageRecord(task="embed", input_tokens=5)
    assert r.task == "embed" and r.input_tokens == 5


def test_attribution_fields_accept_values():
    tid, bid, iid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    r = UsageRecord(task="chat", tenant_id=tid, brain_id=bid, identity_id=iid,
                    model_id="anthropic/claude")
    assert (r.tenant_id, r.brain_id, r.identity_id, r.model_id) == (
        tid, bid, iid, "anthropic/claude")


# ---- the PROVIDER stamps its own model_id onto every emitted record ----
# The engine knows its own model (always), but nothing about tenant/brain/identity — those stay
# None here and are stamped only by an optional per-tenant provider. We drive real
# emits through LiteLLMProvider's two emit helpers (the exact boundary the usage seam added,
# mirroring test_provider_usage_meter.py) and capture via the always-on sink.

def _provider(task=Task.EXTRACT):
    cfg = ModelConfig(models={t: f"bedrock/model-{t.value}" for t in Task}, aws_region="us-west-2")
    return LiteLLMProvider(cfg, task)


def test_emit_usage_stamps_inference_model_id_and_leaves_tenant_none():
    p = _provider(Task.RECONCILE)
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=50, completion_tokens=12))
    seen: list[UsageRecord] = []
    set_usage_sink(seen.append)
    p._emit_usage(resp)
    assert len(seen) == 1
    rec = seen[0]
    assert rec.model_id == "bedrock/model-reconcile"   # the provider's resolved inference model
    # OSS: the engine stamps ONLY its model — tenant/brain/identity belong to a downstream layer.
    assert rec.tenant_id is None and rec.brain_id is None and rec.identity_id is None


def test_emit_usage_stamps_embed_model_id():
    p = _provider(Task.EMBED)
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=80, completion_tokens=0))
    seen: list[UsageRecord] = []
    set_usage_sink(seen.append)
    p._emit_usage(resp, is_embed=True)
    assert len(seen) == 1
    assert seen[0].model_id == "bedrock/model-embed"    # the embed model id, not the chat one
    assert seen[0].output_tokens == 0                   # embeddings still zero out output


def test_emit_usage_stamps_embed_override_model_id():
    # for_embedder overrides the embed model — the stamped model_id must reflect the override.
    cfg = ModelConfig(models={t: f"bedrock/model-{t.value}" for t in Task}, aws_region="us-west-2")
    p = LiteLLMProvider(cfg, Task.EMBED, embed_override="bedrock/custom-embed")
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=0))
    seen: list[UsageRecord] = []
    set_usage_sink(seen.append)
    p._emit_usage(resp, is_embed=True)
    assert seen[0].model_id == "bedrock/custom-embed"


def test_emit_usage_still_records_when_model_map_empty():
    # Regression guard: stamping model_id must NOT break the fail-open emit when the model map is
    # empty (the existing test_provider_usage_meter boundary shape) — model_id is None, tokens land.
    cfg = ModelConfig(models={}, aws_region="us-west-2")
    p = LiteLLMProvider(cfg, Task.EXTRACT)
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30))
    seen: list[UsageRecord] = []
    set_usage_sink(seen.append)
    p._emit_usage(resp)
    assert len(seen) == 1
    assert seen[0].input_tokens == 120 and seen[0].output_tokens == 30  # record still emitted
    assert seen[0].model_id is None                                     # unknown → None, not a raise


def test_stream_stamps_model_id_and_leaves_tenant_none(monkeypatch):
    import litellm
    cfg = ModelConfig(models={t: "bedrock/us.anthropic.claude-opus-4-8" for t in Task},
                      aws_region="us-west-2")
    p = LiteLLMProvider(cfg, Task.CHAT)
    chunks = [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="A "))]),
              SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="graph."))]),
              SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=120,
                                                                completion_tokens=45))]
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))
    seen: list[UsageRecord] = []
    set_usage_sink(seen.append)
    out = list(p.stream("hello"))
    assert out == ["A ", "graph."]                       # yielded text UNCHANGED
    assert len(seen) == 1
    rec = seen[0]
    assert rec.model_id == "bedrock/us.anthropic.claude-opus-4-8"
    assert rec.tenant_id is None and rec.brain_id is None and rec.identity_id is None
