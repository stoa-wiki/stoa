from stoa.providers.catalog import reranker_catalog, union_catalog


def test_reranker_catalog_always_has_none_option():
    opts = reranker_catalog(["bedrock"], local_available=False)
    assert opts[0]["id"] == ""            # the None / off option is always first
    assert opts[0]["label"].lower() in ("none", "off", "none (off)")


def test_reranker_catalog_includes_local_only_when_available():
    with_local = reranker_catalog([], local_available=True)
    without = reranker_catalog([], local_available=False)
    assert any(o["id"].startswith("local/") for o in with_local)
    assert not any(o["id"].startswith("local/") for o in without)


def test_reranker_catalog_includes_bedrock_hosted_when_configured():
    opts = reranker_catalog(["bedrock"], local_available=False)
    ids = [o["id"] for o in opts]
    assert "bedrock/cohere.rerank-v3-5:0" in ids
    assert "bedrock/amazon.rerank-v1:0" in ids
    # each hosted option is tagged with its provider for the grouped dropdown
    assert all(o.get("provider") == "bedrock" for o in opts if o["id"].startswith("bedrock/"))


def test_union_catalog_has_reranker_stage():
    cat = union_catalog(["bedrock"])
    assert "reranker" in cat
    assert any(o["id"] == "" for o in cat["reranker"])  # None option present
