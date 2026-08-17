"""DB-backed run of the functional-gate DETERMINISTIC tier: drives every feature's REAL code against the
tailored gold on testcontainers pg17 + a filesystem bundle store, and asserts the GATE CODE is correct
(five results, no measurement crash). The per-feature PASS/FAIL is the discover-and-fix output — printed
for the readout; a real failure here is a discovered edge case for the orchestrator to fix."""
from __future__ import annotations

from pathlib import Path

from stoa.eval import functional as S
from stoa.providers.storage import FilesystemStorage

EVAL_DIR = str(Path(__file__).resolve().parent.parent / "eval")


def _run(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    return S.run_functional_gate(session=db_session, storage=storage, eval_dir=EVAL_DIR)


def test_gate_runs_all_five_features_without_crashing(db_session, tmp_path, capsys):
    results = _run(db_session, tmp_path)
    assert [r.feature for r in results] == ["F", "G2", "B1", "A", "C"]
    for r in results:
        assert "error" not in r.metrics, f"{r.feature} measurement crashed: {r.metrics.get('error')}"
    # print the readout so the run surfaces the real numbers (pytest -s).
    print("\n" + S.render_functional_gate(results))


def test_individual_drivers_produce_expected_metric_shapes(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    f = S.measure_f(db_session, EVAL_DIR)
    assert f["twins_total"] >= 8 and "automerge_precision" in f
    g2 = S.measure_g2(db_session, EVAL_DIR)
    assert g2["calls_off"] >= g2["calls_on"] and "contradictions_lost" in g2
    b1 = S.measure_b1(db_session, storage, EVAL_DIR)
    assert b1["must_fail_total"] >= 5 and b1["must_clean_total"] >= 3
    a = S.measure_a(EVAL_DIR)
    assert a["n_provenance"] >= 10 and a["n_fabrication"] >= 10
    c = S.measure_c(EVAL_DIR)
    assert c["n_decisions"] >= 15 and "degrade_parity" in c


def test_cli_functional_gate_exit_contract(pg_url, monkeypatch, capsys):
    """The `stoa eval functional-gate` CLI wiring: on a real DB it prints the readout and exits 0 when
    every feature passes (exit 2 on any failure — same contract as `run --baseline`)."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session, sessionmaker

    import stoa.cli as cli
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    monkeypatch.setattr(cli, "make_session_factory", lambda settings: factory)

    rc = cli.main(["eval", "functional-gate", "--eval-dir", EVAL_DIR])
    out = capsys.readouterr().out
    assert "functional-gate" in out and "OVERALL: PASS" in out
    assert rc == 0
    engine.dispose()
