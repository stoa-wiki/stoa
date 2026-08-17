from stoa.config import Settings


def test_gate_config_defaults():
    s = Settings(_env_file=None)
    assert s.retrieval_gate is True           # always-on adaptive gate
    assert s.gate_agreement_topk == 3
    assert s.gate_agreement_min == 2          # pin the exact default (calibration-relevant)


def test_ppr_default_flipped_on_gated():
    # PPR is default-on: it's free + additive-safe + now fired adaptively by the gate
    # (monotonic-safe). The gate decides per-query when it actually runs.
    s = Settings(_env_file=None)
    assert s.retrieval_ppr is True


def test_gate_env_override(monkeypatch):
    monkeypatch.setenv("STOA_RETRIEVAL_GATE", "false")
    monkeypatch.setenv("STOA_GATE_AGREEMENT_MIN", "2")
    s = Settings(_env_file=None)
    assert s.retrieval_gate is False
    assert s.gate_agreement_min == 2
