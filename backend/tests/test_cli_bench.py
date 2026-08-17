"""Tests for the `stoa eval bench` sub-subcommand (the honest retrieval benchmark on the CLI).

Three tiers, mirroring the discipline in test_cli_eval.py:
* PARSE — argparse-level: the `bench` parser exists and its args/defaults parse (no DB, no provider).
* GEN   — `bench --gen` writes the deterministic corpus + bucketed queries and exits 0 (no DB, no
  provider); the emitted queries.yaml is accepted by load_eval_set.
* RUN   — `bench` end-to-end under FakeLLM on a real Postgres (db_session; skips without a database).
  Drives the CLI entrypoint over a tiny temp corpus + hand-written bucketed queries — proves the
  dispatch wiring (load_eval_set → get_llm → session_scope → run_bench → render + gate summary +
  --save). Judge-free by default, so it NEVER needs Bedrock.
"""
import json
from contextlib import contextmanager

import pytest

import stoa.cli as cli_mod
from stoa.cli import build_parser, main
from stoa.eval.fixtures import load_eval_set
from stoa.providers.llm import FakeLLM


# ── PARSE ─────────────────────────────────────────────────────────────────────────────────────────
def test_bench_parser_exists_with_defaults():
    """The `bench` sub-subcommand parses and its defaults match the spec (no DB needed)."""
    parser = build_parser()
    ns = parser.parse_args(["eval", "bench", "--gen"])
    assert ns.command == "eval" and ns.eval_command == "bench"
    assert ns.gen is True
    assert ns.size == "medium"
    assert ns.seed == 7
    assert ns.corpus == "eval/bench_corpus"
    assert ns.queries == "eval/queries_bench.yaml"
    assert ns.judge_model == ""
    assert ns.save is None


def test_bench_help_surface(capsys):
    """Emit the sub-subcommand's --help so the exact arg surface shows up under `pytest -s`, and
    assert every documented flag is present."""
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["eval", "bench", "--help"])
    help_text = capsys.readouterr().out
    print("\n===== stoa eval bench --help =====\n" + help_text)
    for flag in ("--gen", "--size", "--seed", "--corpus", "--queries", "--judge-model", "--save"):
        assert flag in help_text


def test_bench_parser_accepts_explicit_args():
    parser = build_parser()
    ns = parser.parse_args([
        "eval", "bench", "--size", "small", "--seed", "3",
        "--corpus", "c/dir", "--queries", "q.yaml",
        "--judge-model", "bedrock/amazon.nova-premier-v1:0", "--save", "out.json",
    ])
    assert ns.eval_command == "bench"
    assert ns.gen is False           # store_true default
    assert ns.size == "small" and ns.seed == 3
    assert ns.corpus == "c/dir" and ns.queries == "q.yaml"
    assert ns.judge_model == "bedrock/amazon.nova-premier-v1:0"
    assert ns.save == "out.json"


# ── GEN (no DB, no provider) ────────────────────────────────────────────────────────────────────
def test_bench_gen_writes_corpus_and_loadable_queries(tmp_path):
    """`bench --gen` writes the corpus docs + a queries.yaml that load_eval_set accepts, and exits 0
    without touching a DB or provider."""
    corpus = tmp_path / "c"
    queries = tmp_path / "q.yaml"
    rc = main(["eval", "bench", "--gen", "--size", "small",
               "--corpus", str(corpus), "--queries", str(queries)])
    assert rc == 0

    # corpus docs written (gold-bearing docs are deterministic filenames)
    assert corpus.is_dir()
    md_files = list(corpus.glob("*.md"))
    assert md_files, "expected the generated corpus to contain .md docs"
    assert (corpus / "project-leads.md").exists()   # a known gold doc from the fact-graph

    # the emitted queries file is a valid eval set (bucketed queries present)
    assert queries.is_file()
    es = load_eval_set(str(queries))
    assert len(es.queries) > 0
    assert any(q.id.startswith("mh-") for q in es.queries)   # multi-hop bucket present


# ── RUN (DB-backed, FakeLLM; skips without a database) ───────────────────────────────────────────
def _tiny_bench_corpus_and_queries(tmp_path):
    """A 2-doc corpus + a hand-written bucketed queries.yaml (one gated + one control query), mirroring
    the fast FakeLLM wiring pattern in test_bench_runner.py."""
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle. It builds widgets.")
    (corpus / "globex.md").write_text("Globex operates in Tokyo. It manufactures gadgets.")
    queries = tmp_path / "q.yaml"
    queries.write_text(
        "seed_k: 8\n"
        "queries:\n"
        "  - id: mh-1\n"
        "    question: Where do Acme and Globex operate?\n"
        "    content_type: narrative\n"
        "    relevant_source_ids: [acme.md, globex.md]\n"
        "    expected_answer_points: [Seattle, Tokyo]\n"
        "    multi_hop: true\n"
        "    must_cite: true\n"
        "  - id: ctrl-1\n"
        "    question: What does Acme build?\n"
        "    content_type: narrative\n"
        "    relevant_source_ids: [acme.md]\n"
        "    expected_answer_points: [widgets]\n"
        "    must_cite: true\n"
    )
    return str(corpus), str(queries)


def _generic_extraction_json():
    """A generic, always-valid extraction payload reused for EVERY FakeLLM call (cycled), so ingest
    can never break on a mis-cycled response and the JSON answer never accidentally 'hits' a point."""
    return json.dumps({
        "entities": [{"name": "Company", "type": "org", "summary": "A generic company"}],
        "relationships": [],
        "claims": [{"entity": "Company", "text": "A company exists"}],
    })


def _wire_bench_fakes(monkeypatch, db_session):
    """Patch get_llm → cycling FakeLLM; session_scope → yields db_session; make_session_factory → None
    (mirrors the wiring in test_cli_eval.py so no real provider/factory is built)."""
    monkeypatch.setattr(cli_mod, "get_llm",
                        lambda s: FakeLLM(responses=[_generic_extraction_json()]))

    @contextmanager
    def _scope(_factory):
        yield db_session
    monkeypatch.setattr(cli_mod, "session_scope", _scope)
    monkeypatch.setattr(cli_mod, "make_session_factory", lambda s: None)


def test_bench_run_prints_report_and_gate_summary(tmp_path, monkeypatch, db_session, capsys):
    """`bench` (run path) ingests once, scores the arms under FakeLLM, prints the per-bucket report +
    the honesty-gate summary, and exits 0 — judge-free (no Bedrock)."""
    corpus, queries = _tiny_bench_corpus_and_queries(tmp_path)
    _wire_bench_fakes(monkeypatch, db_session)
    rc = cli_mod.main(["eval", "bench", "--queries", queries, "--corpus", corpus])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Honest benchmark" in out                  # render_bench_markdown title
    assert "HONESTY GATE" in out                       # gate summary printed
    assert "pass_rate_by_bucket" in out                # gate detail printed


def test_bench_run_save_writes_json_report(tmp_path, monkeypatch, db_session):
    """`bench --save PATH` writes a JSON blob with both the report and the gate fields."""
    corpus, queries = _tiny_bench_corpus_and_queries(tmp_path)
    _wire_bench_fakes(monkeypatch, db_session)
    save = tmp_path / "report.json"
    rc = cli_mod.main(["eval", "bench", "--queries", queries, "--corpus", corpus,
                       "--save", str(save)])
    assert rc == 0
    assert save.is_file()
    blob = json.loads(save.read_text())
    assert "report" in blob and "gate" in blob
    assert set(blob["report"]["arms"]) == {"closed_book", "naive", "stoa"}
    gate = blob["gate"]
    assert set(gate) >= {"kept_ids", "excluded_ids", "pass_rate_by_bucket"}
    # nothing is too easy under FakeLLM → both queries kept, none excluded
    assert len(gate["kept_ids"]) == 2
    assert gate["excluded_ids"] == []
