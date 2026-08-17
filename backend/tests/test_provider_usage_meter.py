"""The LiteLLMProvider emits per-call usage to the active meter, fail-open. We don't call real
litellm here — we exercise the private _emit_usage helper against synthetic response objects,
which is exactly the boundary we added."""
from types import SimpleNamespace

from stoa.eval.usage import usage_capture
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task


def _provider(task=Task.EXTRACT):
    # ModelConfig's first field is `models` (a per-task map); no `provider` field. _emit_usage
    # only reads self._task, so an empty model map is fine for this boundary test.
    cfg = ModelConfig(models={}, aws_region="us-west-2")
    return LiteLLMProvider(cfg, task)


def test_emit_usage_records_tokens_from_response():
    p = _provider(Task.EXTRACT)
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30))
    with usage_capture() as meter:
        p._emit_usage(resp)
    t = meter.totals()
    assert t.input_tokens == 120
    assert t.output_tokens == 30
    assert t.by_task["extract"].calls == 1


def test_emit_usage_failopen_on_missing_usage():
    # A response with no .usage (or None) must record nothing, never raise.
    p = _provider()
    with usage_capture() as meter:
        p._emit_usage(SimpleNamespace())          # no .usage attr
        p._emit_usage(SimpleNamespace(usage=None))  # explicit None
        p._emit_usage(SimpleNamespace(usage=SimpleNamespace()))  # usage but no token fields
    assert meter.totals().calls == 0


def test_emit_usage_noop_without_active_meter():
    # Outside a capture, _emit_usage is a silent no-op (hot chat path pays nothing).
    p = _provider()
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2))
    p._emit_usage(resp)   # must not raise


def test_emit_usage_embed_zeroes_output_tokens():
    # Embeddings have no completion; even if litellm reports completion_tokens, we record 0 out.
    p = _provider(Task.EMBED)
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=80, completion_tokens=15))
    with usage_capture() as meter:
        p._emit_usage(resp, is_embed=True)
    t = meter.totals()
    assert t.input_tokens == 80
    assert t.output_tokens == 0
    assert t.by_task["embed"].calls == 1


# ---------------------------------------------------------------------------------------------------
# The INERT `_usage_attribution` hook — the emitted UsageRecord's tenant/identity
# stamp. Default = empty (tenant_id/identity_id stay None → byte-identical single-user). A per-tenant
# subclass overrides it so the METER attributes each call to the owning tenant — WITHOUT it, the spend-cap
# accumulator (which sums usage_events for a tenant) never grows and the cap is toothless. Mirrors the
# reranker's overridable `_usage_record` hook applied to the LLM seam.
# ---------------------------------------------------------------------------------------------------

def test_usage_attribution_default_is_empty_byte_identical():
    """The base provider stamps NO tenant/identity on its usage records (default hook → {}), so the
    single-user meter records tenant_id=None exactly as today (byte-identical)."""
    p = _provider(Task.CHAT)
    assert p._usage_attribution() == {}
    seen = []
    set_usage_sink(seen.append)
    try:
        p._emit_usage(SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5)))
    finally:
        set_usage_sink(None)
    assert len(seen) == 1
    assert seen[0].tenant_id is None and seen[0].identity_id is None


def test_emit_usage_applies_usage_attribution_override():
    """A subclass overriding `_usage_attribution` stamps those fields onto the emitted UsageRecord —
    so an installed sink/cap sees the owning tenant on a NON-streamed call (complete/extract/embed)."""
    import uuid
    TENANT = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")

    class Stamped(LiteLLMProvider):
        def _usage_attribution(self):
            return {"tenant_id": TENANT}

    p = Stamped(ModelConfig(models={}, aws_region="us-west-2"), Task.EXTRACT)
    seen = []
    set_usage_sink(seen.append)
    try:
        p._emit_usage(SimpleNamespace(usage=SimpleNamespace(prompt_tokens=30, completion_tokens=8)))
    finally:
        set_usage_sink(None)
    assert len(seen) == 1 and seen[0].tenant_id == TENANT


def test_stream_usage_applies_usage_attribution_override(monkeypatch):
    """The STREAMED synthesis path (portal /ask + hosted-MCP stoa_ask) must ALSO stamp the tenant on the
    emitted UsageRecord — else the primary billable call (a 'question') is dropped by a tenant-scoped
    sink and the cap never accumulates. This is the toothless-cap hole this hook closes."""
    import uuid
    TENANT = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")

    class Stamped(LiteLLMProvider):
        def _usage_attribution(self):
            return {"tenant_id": TENANT}

    cfg = ModelConfig(models={t: "bedrock/us.anthropic.claude-opus-4-8" for t in Task},
                      aws_region="us-west-2")
    p = Stamped(cfg, Task.CHAT)
    chunks = [_sp(content="Par"), _sp(content="is"),
              _sp(usage=SimpleNamespace(prompt_tokens=100, completion_tokens=2))]
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))
    seen = []
    set_usage_sink(seen.append)
    out = list(p.stream("capital of France?"))
    assert out == ["Par", "is"]
    assert len(seen) == 1 and seen[0].tenant_id == TENANT
    assert seen[0].task == "chat" and seen[0].input_tokens == 100


def test_complete_emits_usage(monkeypatch):
    # LiteLLMProvider.complete() must emit token usage (it's used at ingest by describe/denoise/
    # reconcile via llm.complete()); previously it inherited the base stream-draining complete()
    # which emitted nothing, undercounting per-doc ingest tokens.
    import litellm
    cfg = ModelConfig(models={Task.RECONCILE: "bedrock/some-model"}, aws_region="us-west-2")
    p = LiteLLMProvider(cfg, Task.RECONCILE)
    fake_resp = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=50, completion_tokens=12),
        choices=[SimpleNamespace(message=SimpleNamespace(content="a verdict"))])
    monkeypatch.setattr(litellm, "completion", lambda **kw: fake_resp)
    with usage_capture() as meter:
        out = p.complete("some prompt")
    assert out == "a verdict"
    t = meter.totals()
    assert t.input_tokens == 50
    assert t.output_tokens == 12
    assert t.by_task["reconcile"].calls == 1


# ---- the STREAMED answer path emits usage (was deliberately unmetered) ----
# stream() is what portal /ask + hosted-MCP stoa_ask use to write the answer. Previously it
# emitted NO usage, so streamed answers were unmetered. Now, when a consumer is listening (an
# eval capture or an installed usage sink), it emits a UsageRecord after the stream drains —
# preferring litellm's real usage off the final chunk, else offline token_counter — without
# changing the yielded text, and never raising into the stream.
import logging  # noqa: E402

import litellm  # noqa: E402
import pytest  # noqa: E402

from stoa.eval.usage import set_usage_sink  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_sink():
    try:
        yield
    finally:
        set_usage_sink(None)


def _sp(*, content=None, usage=None):
    """A minimal streamed chunk. Uses SimpleNamespace (not Mock) so a missing `.usage` reads as
    None (a Mock would auto-create a truthy attribute and defeat the usage-capture path)."""
    if usage is not None:
        return SimpleNamespace(choices=[], usage=usage)   # final usage-only chunk (include_usage)
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content))])


def _stream_provider(task=Task.CHAT):
    cfg = ModelConfig(models={t: "bedrock/us.anthropic.claude-opus-4-8" for t in Task},
                      aws_region="us-west-2")
    return LiteLLMProvider(cfg, task)


def test_stream_emits_usage_from_final_chunk_to_sink(monkeypatch):
    # litellm's include_usage puts real counts on the last chunk; we emit those verbatim.
    p = _stream_provider(Task.CHAT)
    chunks = [_sp(content="A "), _sp(content="graph."), _sp(content=None),
              _sp(usage=SimpleNamespace(prompt_tokens=120, completion_tokens=45))]
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))
    seen = []
    set_usage_sink(seen.append)
    out = list(p.stream("hello"))
    assert out == ["A ", "graph."]                    # yielded text UNCHANGED
    assert len(seen) == 1
    rec = seen[0]
    assert rec.task == "chat"
    assert rec.input_tokens == 120 and rec.output_tokens == 45


def test_stream_falls_back_to_token_counter_when_no_usage_chunk(monkeypatch):
    # No usage chunk (provider/litellm didn't include it): count prompt + accumulated output offline.
    p = _stream_provider(Task.CHAT)
    chunks = [_sp(content="one "), _sp(content="two three"), _sp(content=None)]
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))
    monkeypatch.setattr("stoa.providers.llm.count_tokens", lambda text, model: 100 if "hello" in text else 7)
    seen = []
    set_usage_sink(seen.append)
    out = list(p.stream("hello"))
    assert out == ["one ", "two three"]
    assert len(seen) == 1
    assert seen[0].input_tokens == 100 and seen[0].output_tokens == 7  # nonzero, from token_counter


def test_stream_usage_emit_survives_a_raising_sink(monkeypatch):
    # Resiliency: a usage sink that throws must NOT break (or truncate) the user's answer.
    p = _stream_provider(Task.CHAT)
    chunks = [_sp(content="hi "), _sp(content="there"),
              _sp(usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2))]
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))

    def _boom(_rec):
        raise RuntimeError("ledger down")
    set_usage_sink(_boom)
    out = list(p.stream("q"))          # must not raise
    assert out == ["hi ", "there"]     # full answer still delivered


def test_stream_is_byteidentical_noop_when_nobody_listening(monkeypatch):
    # Default (no sink, no eval capture): the hot chat path is unchanged — no stream_options added
    # to the request and no usage side-effect. Proves the "default no-op / byte-identical" contract.
    p = _stream_provider(Task.CHAT)
    calls = {}

    def _capture(**kw):
        calls.update(kw)
        return iter([_sp(content="x "), _sp(content="y"), _sp(content=None)])
    monkeypatch.setattr(litellm, "completion", _capture)
    out = list(p.stream("q"))
    assert out == ["x ", "y"]
    assert "stream_options" not in calls   # request identical to the unmetered path when no consumer


def test_stream_input_only_usage_chunk_backfills_output(monkeypatch):
    # MINOR 1: a partial usage chunk (prompt_tokens set, completion_tokens=0) must NOT under-bill
    # output — the accumulated output_text is in hand, so backfill the 0 via token_counter.
    p = _stream_provider(Task.CHAT)
    chunks = [_sp(content="alpha "), _sp(content="beta"),
              _sp(usage=SimpleNamespace(prompt_tokens=120, completion_tokens=0))]
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))
    # token_counter is only consulted for the missing side (output here).
    monkeypatch.setattr("stoa.providers.llm.count_tokens",
                        lambda text, model: 11 if "alpha" in text else 999)
    seen = []
    set_usage_sink(seen.append)
    out = list(p.stream("q"))
    assert out == ["alpha ", "beta"]
    assert len(seen) == 1
    assert seen[0].input_tokens == 120          # kept from the real usage chunk
    assert seen[0].output_tokens == 11          # backfilled from token_counter (not 0)


def test_stream_output_only_usage_chunk_backfills_input(monkeypatch):
    # Symmetric MINOR 1: completion_tokens set, prompt_tokens=0 → backfill input from the prompt.
    p = _stream_provider(Task.CHAT)
    chunks = [_sp(content="hi"),
              _sp(usage=SimpleNamespace(prompt_tokens=0, completion_tokens=45))]
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))
    monkeypatch.setattr("stoa.providers.llm.count_tokens",
                        lambda text, model: 77 if text == "q" else 0)
    seen = []
    set_usage_sink(seen.append)
    list(p.stream("q"))
    assert len(seen) == 1
    assert seen[0].input_tokens == 77           # backfilled from the prompt
    assert seen[0].output_tokens == 45          # kept from the real usage chunk


def test_stream_request_carries_stream_options_when_listening(monkeypatch):
    # MINOR 2 (mirror of the byte-identical test): when a sink IS installed, the request DOES
    # carry stream_options={"include_usage": True} so litellm asks the provider for real counts.
    p = _stream_provider(Task.CHAT)
    calls = {}

    def _capture(**kw):
        calls.update(kw)
        return iter([_sp(content="x "), _sp(content="y"), _sp(content=None)])
    monkeypatch.setattr(litellm, "completion", _capture)
    set_usage_sink(lambda _rec: None)
    out = list(p.stream("q"))
    assert out == ["x ", "y"]
    assert calls.get("stream_options") == {"include_usage": True}


def test_stream_usage_emit_failure_is_LOGGED(monkeypatch, caplog):
    # The _emit_stream_usage swallow must be DETECTABLE, not silent. Force the emit path itself to
    # throw (record_usage raising is impossible in prod, but count_tokens can); assert it logs a
    # warning and the streamed answer is still fully delivered.
    p = _stream_provider(Task.CHAT)
    chunks = [_sp(content="ans"), _sp(content="wer")]   # no usage chunk → fallback to count_tokens
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(chunks))

    def _boom(_text, _model):
        raise RuntimeError("counter exploded")
    monkeypatch.setattr("stoa.providers.llm.count_tokens", _boom)
    set_usage_sink(lambda _rec: None)
    # A prior in-process `alembic upgrade` test runs fileConfig(disable_existing_loggers=True),
    # flipping this module logger's `.disabled` for the rest of the session (suite artifact only —
    # prod migrates in a subprocess). caplog.at_level doesn't reset `.disabled`, so re-enable it.
    logging.getLogger("stoa.providers.llm").disabled = False
    with caplog.at_level(logging.WARNING, logger="stoa.providers.llm"):
        out = list(p.stream("q"))          # must not raise
    assert out == ["ans", "wer"]           # full answer still delivered
    assert any(r.levelno == logging.WARNING and "usage" in r.getMessage().lower()
               for r in caplog.records)
