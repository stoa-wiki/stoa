"""Fail-closed egress-lock: a config-driven model-string allowlist that keeps ALL inference on the
approved boundary. DEFAULT-OFF (empty allowlist ⇒ feature disabled ⇒ zero behavior change), so an
existing deployment is byte-identical. Generic (no AWS-isms): the operator sets STOA_MODEL_ALLOWED_
PREFIXES to a comma-list of litellm provider prefixes (e.g. "bedrock/,local/").

Three surfaces are proven here:
  1. the pure validator (allowed_prefixes / assert_allowed);
  2. the DISPATCH backstop in LiteLLMProvider + HostedReranker (an off-boundary string from ANY
     source is refused BEFORE it reaches litellm — no data egress);
  3. ModelConfig carries the resolved allowlist so dispatch can enforce it.
The WRITE-path (PUT /brains/{id}/models 422) enforcement is proven in tests requiring a DB below.

litellm is mocked at the SDK boundary — no network, no real model call.
"""
from unittest import mock

import pytest

from stoa.config import Settings
from stoa.providers.egress_lock import EgressLockError, allowed_prefixes, assert_allowed
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task, resolve_model_config


# --------------------------------------------------------------------------- the pure validator ----

def test_egress_lock_error_is_a_valueerror():
    # A ValueError subclass so the LLM seam's `except ValueError: raise` (structured path) re-raises it
    # RAW rather than masking it as a mapped provider error.
    assert issubclass(EgressLockError, ValueError)


def test_allowed_prefixes_unset_is_empty_feature_off():
    assert allowed_prefixes(Settings(_env_file=None)) == ()


def test_allowed_prefixes_parses_comma_list():
    s = Settings(_env_file=None, model_allowed_prefixes="bedrock/,local/")
    assert allowed_prefixes(s) == ("bedrock/", "local/")


def test_allowed_prefixes_strips_whitespace_and_drops_empties():
    s = Settings(_env_file=None, model_allowed_prefixes="  bedrock/ , , local/ ,")
    assert allowed_prefixes(s) == ("bedrock/", "local/")


def test_assert_allowed_permits_listed_prefixes():
    allow = ("bedrock/", "local/")
    assert_allowed("bedrock/us.anthropic.claude-opus-4-8", allow)  # must not raise
    assert_allowed("local/bge-small-en-v1.5", allow)               # must not raise


def test_assert_allowed_rejects_offboundary_model():
    with pytest.raises(EgressLockError):
        assert_allowed("openai/gpt-5.6", ("bedrock/", "local/"))


def test_assert_allowed_empty_allowlist_is_a_noop_disabled():
    # Empty allowlist = feature OFF → anything passes (byte-identical default).
    assert_allowed("openai/gpt-5.6", ())
    assert_allowed("literally-anything", ())


def test_assert_allowed_none_or_empty_model_is_a_noop():
    # Nothing to dispatch → nothing to check (must not raise).
    assert_allowed(None, ("bedrock/",))
    assert_allowed("", ("bedrock/",))


def test_assert_allowed_is_case_sensitive():
    # litellm provider prefixes are lowercase; a case flip must NOT sneak past the boundary.
    with pytest.raises(EgressLockError):
        assert_allowed("Bedrock/foo", ("bedrock/",))


def test_assert_allowed_message_is_actionable():
    with pytest.raises(EgressLockError) as exc:
        assert_allowed("openai/gpt-5.6", ("bedrock/", "local/"))
    msg = str(exc.value)
    assert "openai/gpt-5.6" in msg          # names the offending model
    assert "bedrock/" in msg and "local/" in msg   # names the boundary


# ------------------------------------------------------------ ModelConfig carries the allowlist ----

def test_model_config_allowed_prefixes_defaults_empty():
    cfg = ModelConfig(models={t: "bedrock/x" for t in Task})
    assert cfg.allowed_prefixes == ()


def test_resolve_model_config_populates_allowed_prefixes():
    s = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2",
                 model_allowed_prefixes="bedrock/,local/")
    assert resolve_model_config(s).allowed_prefixes == ("bedrock/", "local/")


def test_resolve_model_config_empty_allowlist_is_byte_identical_default():
    s = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2")
    assert resolve_model_config(s).allowed_prefixes == ()


# --------------------------------------------------------- DISPATCH backstop (LiteLLMProvider) -----

def _locked_cfg(chat_model="bedrock/us.anthropic.claude-opus-4-8",
                embed_model="bedrock/amazon.titan-embed-text-v2:0",
                allow=("bedrock/", "local/")):
    models = {t: "bedrock/us.anthropic.claude-opus-4-8" for t in Task}
    models[Task.CHAT] = chat_model
    models[Task.EMBED] = embed_model
    return ModelConfig(models=models, aws_region="us-west-2", allowed_prefixes=allow)


def _delta(text):
    chunk = mock.Mock()
    chunk.choices = [mock.Mock(delta=mock.Mock(content=text))]
    return chunk


def _message(text):
    return mock.Mock(choices=[mock.Mock(message=mock.Mock(content=text))])


def test_stream_refuses_offboundary_model_before_any_litellm_call():
    llm = LiteLLMProvider(_locked_cfg(chat_model="openai/gpt-5.6")).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion") as comp:
        with pytest.raises(EgressLockError):
            list(llm.stream("p"))
    assert comp.call_count == 0        # controlled boundary refusal — NOT a data egress


def test_complete_refuses_offboundary_model_before_any_litellm_call():
    llm = LiteLLMProvider(_locked_cfg(chat_model="openai/gpt-5.6")).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion") as comp:
        with pytest.raises(EgressLockError):
            llm.complete("p")
    assert comp.call_count == 0


def test_complete_cached_refuses_offboundary_model_before_any_litellm_call():
    llm = LiteLLMProvider(_locked_cfg(chat_model="openai/gpt-5.6")).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion") as comp:
        with pytest.raises(EgressLockError):
            llm.complete_cached(document="doc", instruction="do it")
    assert comp.call_count == 0


def test_complete_structured_refuses_offboundary_model_before_any_litellm_call():
    llm = LiteLLMProvider(_locked_cfg(chat_model="openai/gpt-5.6")).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion") as comp:
        with pytest.raises(EgressLockError):
            llm.complete_structured("p", schema={"type": "object"}, tool_name="x")
    assert comp.call_count == 0


def test_embed_refuses_offboundary_model_before_any_litellm_call():
    llm = LiteLLMProvider(_locked_cfg(embed_model="openai/text-embedding-3-small"))
    with mock.patch("stoa.providers.llm.litellm.embedding") as emb:
        with pytest.raises(EgressLockError):
            llm.embed("text")
    assert emb.call_count == 0


def test_dispatch_allows_an_onboundary_model():
    llm = LiteLLMProvider(_locked_cfg(chat_model="bedrock/us.anthropic.claude-opus-4-8")).for_task(
        Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi"), _delta(None)])) as comp:
        out = list(llm.stream("p"))
    assert out == ["hi"]
    assert comp.call_count == 1        # on-boundary model dispatches normally


def test_empty_allowlist_dispatch_is_byte_identical_offboundary_passes():
    # DEFAULT-OFF proof: with NO allowlist, an openai model dispatches exactly as today (no refusal).
    cfg = _locked_cfg(chat_model="openai/gpt-5.6", allow=())
    llm = LiteLLMProvider(cfg).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion",
                    return_value=iter([_delta("hi"), _delta(None)])) as comp:
        out = list(llm.stream("p"))
    assert out == ["hi"]
    assert comp.call_count == 1


def test_local_embed_is_never_egress_checked_runs_on_cpu(monkeypatch):
    """A `local/` embed runs on the user's own CPU (fastembed, NOT litellm) → it never leaves the box,
    so it is NOT subject to the egress check even when `local/` isn't on the allowlist. It branches away
    before the check, exactly like the pre-existing free-local-embed path."""
    from stoa.providers import local_embedder as le

    class _Stub:
        def __init__(self, model_id):
            self.model_id = model_id

        def embed(self, text):
            return [0.5] * 384

    monkeypatch.setattr(le, "get_local_embedder", lambda mid: _Stub(mid))
    # allowlist is bedrock-only (local/ NOT listed), yet a local embed must still run.
    llm = LiteLLMProvider(_locked_cfg(embed_model="local/bge-small-en-v1.5",
                                      allow=("bedrock/",))).for_embedder("local/bge-small-en-v1.5")
    with mock.patch("stoa.providers.llm.litellm.embedding") as emb:
        out = llm.embed("hello")       # must NOT raise EgressLockError
    assert out == [0.5] * 384
    assert emb.call_count == 0


def test_with_task_overrides_preserves_the_allowlist():
    # A pre-existing stored per-brain override merged in must NOT strip the boundary — the merged
    # provider still carries the allowlist, so the override is enforced at dispatch (the red-team path).
    cfg = _locked_cfg()
    llm = LiteLLMProvider(cfg).with_task_overrides({Task.CHAT: "openai/gpt-5.6"}).for_task(Task.CHAT)
    with mock.patch("stoa.providers.llm.litellm.completion") as comp:
        with pytest.raises(EgressLockError):
            list(llm.stream("p"))
    assert comp.call_count == 0


# ------------------------------------------------------------ DISPATCH backstop (HostedReranker) ---

def _hits(n=3):
    from stoa.retrieval.schemas import SeedHit
    return [SeedHit(kind="chunk", ref_id=str(i), brain_id="b", text=f"t{i}", score=0.0)
            for i in range(n)]


def test_hosted_reranker_refuses_offboundary_before_any_litellm_call():
    from stoa.providers.reranker import HostedReranker
    s = Settings(_env_file=None, aws_region="us-west-2", model_allowed_prefixes="bedrock/")
    rr = HostedReranker("cohere/rerank-v3.5", s)
    with mock.patch("stoa.providers.reranker.litellm.rerank") as rk:
        with pytest.raises(EgressLockError):
            rr.rerank("q", _hits(), top_n=3)
    assert rk.call_count == 0           # a hosted rerank egress is refused on-boundary


def test_hosted_reranker_allows_onboundary_model():
    from stoa.providers.reranker import HostedReranker
    s = Settings(_env_file=None, aws_region="us-west-2", model_allowed_prefixes="bedrock/")
    rr = HostedReranker("bedrock/cohere.rerank-v3-5:0", s)
    resp = {"results": [{"index": 0, "relevance_score": 0.9}]}
    with mock.patch("stoa.providers.reranker.litellm.rerank", return_value=resp) as rk:
        out = rr.rerank("q", _hits(2), top_n=1)
    assert rk.call_count == 1
    assert len(out) == 1


def test_hosted_reranker_empty_allowlist_is_byte_identical():
    # DEFAULT-OFF: no allowlist → a hosted rerank dispatches exactly as today (no refusal).
    from stoa.providers.reranker import HostedReranker
    s = Settings(_env_file=None, aws_region="us-west-2")   # no model_allowed_prefixes
    rr = HostedReranker("cohere/rerank-v3.5", s)
    resp = {"results": [{"index": 0, "relevance_score": 0.9}]}
    with mock.patch("stoa.providers.reranker.litellm.rerank", return_value=resp) as rk:
        out = rr.rerank("q", _hits(2), top_n=1)
    assert rk.call_count == 1
    assert len(out) == 1


# ----------------------------------------------------------------- WRITE-path 422 (PUT /models) ----
# DB-backed: overrides get_settings_dep to a Settings carrying the allowlist (a deployment/env boundary
# control — model_allowed_prefixes is NOT a DB-overridable managed field, so it can't be relaxed via the
# settings UI). Brain creation stays on the `fake` provider (no network) since the allowlist is
# independent of the provider.

def _locked_settings(allow="bedrock/,local/"):
    # fake provider (default) → brain creation needs no network; only the allowlist is set.
    return Settings(_env_file=None, model_allowed_prefixes=allow)


def test_put_models_rejects_offboundary_override_422_and_does_not_persist(client_db):
    from stoa.api import deps
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: _locked_settings()
    try:
        bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
        r = client_db.put(f"/brains/{bid}/models", json={"overrides": {"chat": "openai/gpt-5.6"}})
        assert r.status_code == 422
        # actionable: names the offending model + the boundary
        assert "openai/gpt-5.6" in r.text
        # NOT persisted — the read-back shows no openai chat override
        g = client_db.get(f"/brains/{bid}/models").json()
        assert "openai" not in g["stages"]["chat"]["model"]
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_put_models_accepts_onboundary_override(client_db):
    from stoa.api import deps
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: _locked_settings()
    try:
        bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
        r = client_db.put(f"/brains/{bid}/models",
                          json={"overrides": {"chat": "bedrock/us.anthropic.claude-opus-4-8"}})
        assert r.status_code == 200
        g = client_db.get(f"/brains/{bid}/models").json()
        assert g["stages"]["chat"]["model"] == "bedrock/us.anthropic.claude-opus-4-8"
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_put_models_rejects_offboundary_reranker_422(client_db):
    from stoa.api import deps
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: _locked_settings()
    try:
        bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
        r = client_db.put(f"/brains/{bid}/models",
                          json={"overrides": {"reranker": "cohere/rerank-v3.5"}})
        assert r.status_code == 422
        assert "cohere/rerank-v3.5" in r.text
        g = client_db.get(f"/brains/{bid}/models").json()
        assert g["reranker"]["model"] == ""     # not persisted
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_put_models_accepts_onboundary_reranker(client_db):
    from stoa.api import deps
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: _locked_settings()
    try:
        bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
        r = client_db.put(f"/brains/{bid}/models",
                          json={"overrides": {"reranker": "local/ms-marco-MiniLM-L-12-v2"}})
        assert r.status_code == 200
        g = client_db.get(f"/brains/{bid}/models").json()
        assert g["reranker"]["model"] == "local/ms-marco-MiniLM-L-12-v2"
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_put_models_empty_allowlist_persists_any_override_backward_compat(client_db):
    # DEFAULT-OFF: with NO allowlist configured, an off-boundary override persists exactly as today.
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    r = client_db.put(f"/brains/{bid}/models", json={"overrides": {"chat": "openai/gpt-5.6"}})
    assert r.status_code == 200
    assert client_db.get(f"/brains/{bid}/models").json()["stages"]["chat"]["model"] == "openai/gpt-5.6"


# --------------------------------------------- Verify probe (POST /settings/validate-provider) -----
# The owner-only provider-Verify "ping" is a real reachability call — when the lock is on it must NOT
# reach an off-boundary provider (a litellm completion/embedding OR the Ollama /api/tags probe). It is
# refused BEFORE any probe fires; empty allowlist ⇒ Verify behaves exactly as today.

def test_validate_provider_refuses_offboundary_model_when_locked(client_db):
    from stoa.api import deps
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: _locked_settings()
    try:
        with mock.patch("stoa.providers.llm.litellm.completion") as comp, \
             mock.patch("stoa.providers.llm.litellm.embedding") as emb:
            r = client_db.post("/settings/validate-provider",
                               json={"provider": "openai", "model": "openai/gpt-5.6",
                                     "mode": "chat", "openai_api_key": "sk-x"})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert "openai/gpt-5.6" in body["message"]      # actionable boundary message
        assert comp.call_count == 0 and emb.call_count == 0   # NO off-boundary egress
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_validate_provider_probes_onboundary_model_when_locked(client_db):
    from stoa.api import deps
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: _locked_settings()
    try:
        with mock.patch("stoa.providers.llm.litellm.completion",
                        return_value=_message("pong")) as comp:
            r = client_db.post(
                "/settings/validate-provider",
                json={"provider": "bedrock", "model": "bedrock/us.anthropic.claude-opus-4-8",
                      "mode": "chat", "aws_region": "us-west-2"})
        assert r.status_code == 200
        assert r.json()["ok"] is True
        assert comp.call_count == 1        # on-boundary → probed exactly as today
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_validate_provider_empty_allowlist_probes_as_today(client_db):
    # DEFAULT-OFF: no allowlist → an off-boundary model is still probed (Verify unchanged).
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=_message("pong")) as comp:
        r = client_db.post("/settings/validate-provider",
                           json={"provider": "openai", "model": "openai/gpt-5.6",
                                 "mode": "chat", "openai_api_key": "sk-x"})
    assert r.status_code == 200
    assert comp.call_count == 1            # probed as today — no boundary refusal


# ---------------------------------- validate_provider() DIRECT caller (the operator CLI path) ------
# The provider-validation CLI (oss/scripts/validate_providers.py) calls validate_provider() DIRECTLY,
# bypassing the runtime route gate. The boundary must ride the CALL so the dispatch-level guard refuses
# an off-boundary ping regardless of caller (belt-and-suspenders, not a single point of failure).

def test_validate_provider_direct_refuses_offboundary_when_locked():
    from stoa.providers.validate import validate_provider
    allow = ("bedrock/", "local/")
    with mock.patch("stoa.providers.llm.litellm.completion") as comp, \
         mock.patch("stoa.providers.llm.litellm.embedding") as emb:
        ok, msg, models = validate_provider(provider="openai", model="openai/gpt-5.6", mode="chat",
                                            creds={"openai_api_key": "sk-x"}, allowed_prefixes=allow)
    assert ok is False
    assert "openai/gpt-5.6" in msg                      # actionable boundary message
    assert comp.call_count == 0 and emb.call_count == 0  # NO off-boundary egress, any caller


def test_validate_provider_direct_refuses_offboundary_embedding_when_locked():
    from stoa.providers.validate import validate_provider
    allow = ("bedrock/", "local/")
    with mock.patch("stoa.providers.llm.litellm.embedding") as emb:
        ok, msg, _ = validate_provider(provider="openai", model="openai/text-embedding-3-small",
                                       mode="embedding", creds={"openai_api_key": "sk-x"},
                                       allowed_prefixes=allow)
    assert ok is False
    assert emb.call_count == 0


def test_validate_provider_direct_probes_onboundary_when_locked():
    from stoa.providers.validate import validate_provider
    allow = ("bedrock/", "local/")
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=_message("pong")) as comp:
        ok, msg, _ = validate_provider(provider="bedrock",
                                       model="bedrock/us.anthropic.claude-opus-4-8", mode="chat",
                                       creds={"aws_region": "us-west-2"}, allowed_prefixes=allow)
    assert ok is True
    assert comp.call_count == 1                          # on-boundary → probed as today


def test_validate_provider_direct_empty_allowlist_probes_as_today():
    # DEFAULT-OFF: the param defaults to () → off-boundary model is still probed (byte-identical).
    from stoa.providers.validate import validate_provider
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=_message("pong")) as comp:
        ok, msg, _ = validate_provider(provider="openai", model="openai/gpt-5.6", mode="chat",
                                       creds={"openai_api_key": "sk-x"})
    assert comp.call_count == 1                          # no boundary → probes exactly as before
