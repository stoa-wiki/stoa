"""The model catalog is built from curated DEFAULTS + LiteLLM offline metadata — no network. Each
option carries id + label + (when known) context window / cost / embed dim / capability flags."""
from stoa.providers.catalog import provider_catalog


def test_catalog_lists_curated_defaults_per_provider():
    cat = provider_catalog("bedrock")
    ids = {m["id"] for m in cat["chat"]}
    assert "bedrock/us.anthropic.claude-opus-4-8" in ids
    embed_ids = {m["id"] for m in cat["embed"]}
    assert "bedrock/amazon.titan-embed-text-v2:0" in embed_ids


def test_catalog_marks_default_per_task():
    cat = provider_catalog("openai")
    chat_default = [m for m in cat["chat"] if m.get("is_default")]
    assert chat_default and chat_default[0]["id"] == "openai/gpt-5.6-sol"


def test_openai_chat_catalog_includes_gpt_56_family_after_request_shaping():
    """Once per-model request-shaping (strict json_schema) landed, the gpt-5.6 family is safe to
    offer — forced-tools 400'd on it, but json_schema works. Re-added to the OpenAI chat list, and
    gpt-5.6-sol is now the OpenAI EXTRACT/RECONCILE/CHAT default (live-works-verified)."""
    cat = provider_catalog("openai")
    ids = {m["id"] for m in cat["chat"]}
    assert {"openai/gpt-5.6-sol", "openai/gpt-5.6-terra", "openai/gpt-5.6-luna"} <= ids
    # gpt-5.6-sol IS now the chat default (the promotion was live-works-verified, not a RUN_EVAL A/B)
    default_ids = {m["id"] for m in cat["chat"] if m.get("is_default")}
    assert default_ids == {"openai/gpt-5.6-sol"}
    # gpt-5.5 stays selectable (a curated option), just no longer the default
    assert "openai/gpt-5.5" in ids


def test_describe_default_is_the_fast_model_not_chat():
    # The headline per-task invariant: DESCRIBE defaults to the fast tier, NOT chat's strong model.
    cat = provider_catalog("bedrock")
    describe_default = next(m for m in cat["describe"] if m["is_default"])
    chat_default = next(m for m in cat["chat"] if m["is_default"])
    assert "haiku" in describe_default["id"]              # fast tier
    assert describe_default["id"] != chat_default["id"]   # and distinct from chat's default


def test_catalog_enriches_embed_with_dim_when_known():
    cat = provider_catalog("openai")
    small = [m for m in cat["embed"] if m["id"] == "openai/text-embedding-3-small"]
    assert small and small[0]["dim"] == 1536


def test_catalog_unknown_provider_is_empty_not_error():
    assert provider_catalog("nope") == {}


def test_ollama_catalog_has_no_curated_suggestions():
    from stoa.providers.catalog import provider_catalog
    cat = provider_catalog("ollama")
    # No offline-guessable Ollama models — reachability + models come from the live probe.
    assert cat["chat"] == []
    assert cat["embed"] == []


def test_union_catalog_merges_providers_and_tags_each_option():
    from stoa.providers.catalog import union_catalog
    cat = union_catalog(["bedrock", "openai"])
    chat_ids = {m["id"] for m in cat["chat"]}
    assert "bedrock/us.anthropic.claude-opus-4-8" in chat_ids
    assert "openai/gpt-5.5" in chat_ids
    # every option is tagged with its provider (for grouping + badges)
    assert all("provider" in m for m in cat["chat"])
    providers = {m["provider"] for m in cat["chat"]}
    assert providers == {"bedrock", "openai"}


def test_union_catalog_empty_when_no_providers():
    from stoa.providers.catalog import union_catalog
    cat = union_catalog([])
    # model-pool stages are empty with no providers configured
    assert {k: cat[k] for k in ("describe", "extract", "reconcile", "chat", "embed")} == {
        "describe": [], "extract": [], "reconcile": [], "chat": [], "embed": []
    }
    # the reranker stage always offers the None/off option, independent of providers
    assert cat["reranker"][0]["id"] == ""


def test_union_catalog_skips_unknown_provider():
    from stoa.providers.catalog import union_catalog
    cat = union_catalog(["openai", "nope"])
    assert all(m["provider"] == "openai" for m in cat["chat"])


# --- the Anthropic embed dropdown is no longer blank -----------------------------------------

def test_anthropic_embed_offers_cloud_optins_not_blank():
    """Anthropic has no embeddings API, but the embed dropdown must NOT be blank: it offers the cloud
    opt-ins — Voyage (Anthropic's official recommendation) and OpenAI 3-small — so a user can bring a
    second key. (The local option is added separately, only when fastembed is importable.)"""
    from stoa.providers.catalog import provider_catalog
    cat = provider_catalog("anthropic")
    ids = {m["id"] for m in cat["embed"]}
    assert "voyage/voyage-3.5" in ids           # Anthropic's official pick
    assert "openai/text-embedding-3-small" in ids
    assert cat["embed"]                          # not the old empty list


def test_embed_catalog_includes_local_only_when_fastembed_available():
    """The bundled local embedder appears in the embed catalog ONLY when fastembed is importable —
    exactly like reranker_catalog gates the local reranker option (never offer a broken option)."""
    from stoa.providers.catalog import provider_catalog
    with_local = provider_catalog("anthropic", local_embed_available=True)
    without = provider_catalog("anthropic", local_embed_available=False)
    assert any(o["id"].startswith("local/") for o in with_local["embed"])
    assert not any(o["id"].startswith("local/") for o in without["embed"])


def test_local_embed_option_offered_across_providers_when_available():
    """The local embedder is a universal zero-setup embed floor — offered for EVERY provider (not just
    anthropic) when fastembed is importable, mirroring how the local reranker appears provider-wide."""
    from stoa.providers.catalog import provider_catalog
    for prov in ("bedrock", "openai", "anthropic"):
        cat = provider_catalog(prov, local_embed_available=True)
        assert any(o["id"].startswith("local/") for o in cat["embed"]), prov


def test_union_embed_catalog_local_appears_once_not_per_provider():
    """When several providers are configured the local embedder must appear ONCE in the union embed
    list, not duplicated per provider (it's a single bundled backend)."""
    from stoa.providers.catalog import union_catalog
    cat = union_catalog(["bedrock", "openai", "anthropic"], local_embed_available=True)
    local_opts = [o for o in cat["embed"] if o["id"].startswith("local/")]
    assert len(local_opts) == 1
    assert local_opts[0]["provider"] == "local"
