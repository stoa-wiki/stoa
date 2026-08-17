from stoa.config import Settings


def test_ppr_config_defaults():
    s = Settings(_env_file=None)
    # default-ON: PPR is free + additive-safe, now fired adaptively by the
    # retrieval gate (monotonic-safe), so it joins the default path.
    assert s.retrieval_ppr is True
    assert s.ppr_damping == 0.5          # HippoRAG-tuned (high restart = query-anchored)
    assert s.ppr_promote_k == 3
    assert s.ppr_max_nodes == 4000


def test_ppr_env_overrides(monkeypatch):
    monkeypatch.setenv("STOA_RETRIEVAL_PPR", "true")
    monkeypatch.setenv("STOA_PPR_DAMPING", "0.85")
    s = Settings(_env_file=None)
    assert s.retrieval_ppr is True
    assert s.ppr_damping == 0.85
