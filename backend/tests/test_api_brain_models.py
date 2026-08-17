"""Per-brain models API. A brain SNAPSHOTS the instance's per-stage model suggestions at creation
(for a real provider) and then owns concrete per-stage models the user can edit — there is no live
"inherited vs overridden" concept. GET reports each stage's model + derived provider; PUT sets the
per-stage map. The embedder is pinned (changed only via re-embed)."""


def test_get_brain_models_reports_per_stage_model_and_provider(client_db):
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    g = client_db.get(f"/brains/{bid}/models")
    assert g.status_code == 200
    body = g.json()
    assert {"describe", "extract", "reconcile", "chat"} <= set(body["stages"].keys())
    # each stage carries a concrete model + its derived provider; NO inherited/overridden source tag
    assert body["stages"]["chat"]["model"]
    assert body["stages"]["chat"]["provider"]
    assert "source" not in body["stages"]["chat"]
    assert "embedder" in body
    # no single brain-level provider field — each stage names its own
    assert "provider" not in body

    p = client_db.put(f"/brains/{bid}/models", json={"overrides": {"chat": "openai/gpt-5.5"}})
    assert p.status_code == 200
    g2 = client_db.get(f"/brains/{bid}/models").json()
    assert g2["stages"]["chat"]["model"] == "openai/gpt-5.5"
    assert g2["stages"]["chat"]["provider"] == "openai"


def test_get_brain_models_reports_per_stage_provider_for_a_mix(client_db):
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    client_db.put(f"/brains/{bid}/models",
                  json={"overrides": {"chat": "openai/gpt-5.5",
                                      "extract": "bedrock/us.anthropic.claude-opus-4-8"}})
    body = client_db.get(f"/brains/{bid}/models").json()
    assert body["stages"]["chat"]["provider"] == "openai"
    assert body["stages"]["extract"]["provider"] == "bedrock"
    assert "provider" in body["embedder"]
    assert "provider" not in body


def test_create_brain_snapshots_instance_defaults_for_a_real_provider(client_db):
    """A brain created against a real provider freezes the instance's current per-stage suggestions
    into its own map — so a later instance-default change does NOT retroactively move the brain."""
    from stoa.api import deps
    from stoa.config import Settings
    from stoa.models import Brain
    import uuid as _uuid
    # A fully-configured Bedrock instance (region set → embedder + inference all resolve).
    eff = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2")
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: eff
    try:
        bid = client_db.post("/brains", json={"name": "snap"}).json()["id"]
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)

    s = client_db._stoa_session_factory()
    brain = s.get(Brain, _uuid.UUID(bid))
    snap = brain.task_model_overrides or {}
    s.close()
    # all four inference stages were snapshotted into the brain (the embedder is pinned separately)
    assert {"describe", "extract", "reconcile", "chat"} == set(snap.keys())
    assert all(v for v in snap.values())
    assert "embed" not in snap


def test_embed_task_cannot_be_set_as_inference_override(client_db):
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    # an 'embed' key in the per-stage map must be ignored (embedder is pinned, changed via re-embed)
    p = client_db.put(f"/brains/{bid}/models", json={"overrides": {"embed": "openai/text-embedding-3-small"}})
    assert p.status_code == 200
    assert "embed" not in (p.json().get("overrides") or {})


def test_get_brain_models_includes_reranker_default_off(client_db):
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    body = client_db.get(f"/brains/{bid}/models").json()
    assert "reranker" in body
    assert body["reranker"]["model"] == ""          # default: no reranker (off)
    assert body["reranker"]["provider"] == ""


def test_put_brain_reranker_sets_and_clears(client_db):
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    # set a hosted reranker
    p = client_db.put(f"/brains/{bid}/models",
                      json={"overrides": {"reranker": "bedrock/cohere.rerank-v3-5:0"}})
    assert p.status_code == 200
    g = client_db.get(f"/brains/{bid}/models").json()
    assert g["reranker"]["model"] == "bedrock/cohere.rerank-v3-5:0"
    assert g["reranker"]["provider"] == "bedrock"
    # clear it → off
    client_db.put(f"/brains/{bid}/models", json={"overrides": {"reranker": ""}})
    assert client_db.get(f"/brains/{bid}/models").json()["reranker"]["model"] == ""


def test_put_reranker_does_not_leak_into_task_overrides(client_db):
    """The reranker is its own column, NOT an inference task — setting it must not appear in the
    stages map (task_model_overrides)."""
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    client_db.put(f"/brains/{bid}/models", json={"overrides": {"reranker": "local/ms-marco-MiniLM-L-12-v2"}})
    body = client_db.get(f"/brains/{bid}/models").json()
    assert "reranker" not in body["stages"]          # not mixed into the inference stages
    assert body["reranker"]["model"] == "local/ms-marco-MiniLM-L-12-v2"


# ---------------------------------------------------------------- models_shared surfacing + setter
# none-mode client_db (default): the implicit owner owns the NULL-owner brains, so the owner-only setter
# + gate are byte-identical single-user (the owner always passes). These lock the additive response shape
# + the round-trip; the cross-owner / write-grantee red-team lives in test_198_models_share_red_team.py.


def test_models_shared_defaults_false_on_brainout_and_get(client_db):
    created = client_db.post("/brains", json={"name": "b"}).json()
    assert created["models_shared"] is False  # additive default on the create response (BrainOut)
    bid = created["id"]
    got = client_db.get(f"/brains/{bid}").json()
    assert got["models_shared"] is False  # and on GET /brains/{id} (BrainOut)


def test_owner_models_shared_setter_round_trips_both_ways(client_db):
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    on = client_db.post(f"/brains/{bid}/models-shared", json={"enabled": True})
    assert on.status_code == 200 and on.json() == {"models_shared": True}
    assert client_db.get(f"/brains/{bid}").json()["models_shared"] is True
    off = client_db.post(f"/brains/{bid}/models-shared", json={"enabled": False})
    assert off.status_code == 200 and off.json() == {"models_shared": False}
    assert client_db.get(f"/brains/{bid}").json()["models_shared"] is False


def test_models_shared_setter_bad_uuid_404(client_db):
    r = client_db.post("/brains/not-a-uuid/models-shared", json={"enabled": True})
    assert r.status_code == 404


def test_none_mode_owner_edits_models_with_flag_off_byte_identical(client_db):
    """The byte-identical single-user guarantee for the models-shared gate: a none-mode owner (owner_id None →
    is_brain_owner True) can PUT the per-stage models with models_shared OFF (the default) exactly as
    before — the gate never touches the self-hoster. A regression guard: adding the owner-OR-flag gate to
    put_brain_models must NOT change this path."""
    bid = client_db.post("/brains", json={"name": "b"}).json()["id"]
    assert client_db.get(f"/brains/{bid}").json()["models_shared"] is False  # flag off (default)
    p = client_db.put(f"/brains/{bid}/models", json={"overrides": {"chat": "openai/gpt-5.5"}})
    assert p.status_code == 200
    assert client_db.get(f"/brains/{bid}/models").json()["stages"]["chat"]["model"] == "openai/gpt-5.5"


def test_create_brain_snapshots_instance_default_reranker(client_db):
    """A brain created against a real provider whose instance default sets a reranker inherits it —
    the non-empty create() snapshot path (the empty/off default is covered above)."""
    from stoa.api import deps
    from stoa.config import Settings
    # Real Bedrock instance WITH an instance-default reranker configured.
    eff = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2",
                   model_reranker="bedrock/cohere.rerank-v3-5:0")
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: eff
    try:
        bid = client_db.post("/brains", json={"name": "rr"}).json()["id"]
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)
    body = client_db.get(f"/brains/{bid}/models").json()
    assert body["reranker"]["model"] == "bedrock/cohere.rerank-v3-5:0"
    assert body["reranker"]["provider"] == "bedrock"
