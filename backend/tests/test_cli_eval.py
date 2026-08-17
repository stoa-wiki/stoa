import pytest

from stoa.cli import build_parser, main


def test_parser_has_eval_run_and_compare():
    parser = build_parser()
    ns = parser.parse_args(["eval", "run", "--queries", "q.yaml", "--corpus", "c"])
    assert ns.command == "eval" and ns.eval_command == "run"
    assert ns.queries == "q.yaml" and ns.corpus == "c"

    ns2 = parser.parse_args(["eval", "compare", "--queries", "q.yaml", "--corpus", "c",
                             "--graph-depth-a", "1", "--graph-depth-b", "0"])
    assert ns2.eval_command == "compare"
    assert ns2.graph_depth_a == 1 and ns2.graph_depth_b == 0

    ns3 = parser.parse_args(["eval", "run", "--queries", "q.yaml", "--corpus", "c", "--hybrid", "off"])
    assert ns3.hybrid == "off"

    ns4 = parser.parse_args(["eval", "compare", "--queries", "q.yaml", "--corpus", "c",
                             "--hybrid-a", "off", "--hybrid-b", "on"])
    assert ns4.hybrid_a == "off" and ns4.hybrid_b == "on"


def _write_queries(path):
    # a minimal-but-valid eval set so load_eval_set succeeds (or the existence guard passes)
    path.write_text("seed_k: 8\nqueries: []\n")
    return str(path)


def test_eval_run_missing_corpus_dir_friendly_error(tmp_path):
    """Bad --corpus + good --queries: the corpus guard fires with an actionable SystemExit,
    not a raw FileNotFoundError, and before any DB/LLM work."""
    queries = _write_queries(tmp_path / "queries.yaml")
    with pytest.raises(SystemExit) as exc_info:
        main(["eval", "run", "--corpus", "/nonexistent/path/xyz", "--queries", queries])
    msg = str(exc_info.value.code)
    assert "corpus" in msg
    assert "not found" in msg or "not a directory" in msg


def test_eval_run_missing_queries_file_friendly_error(tmp_path):
    """Bad --queries + good --corpus: the queries guard fires with an actionable SystemExit,
    not a raw FileNotFoundError, and before any DB/LLM work. (Queries existence is validated
    before corpus, so this trips the queries guard.)"""
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    bad_queries = "/nonexistent/q.yaml"
    with pytest.raises(SystemExit) as exc_info:
        main(["eval", "run", "--queries", bad_queries, "--corpus", str(corpus)])
    msg = str(exc_info.value.code)
    assert "eval set" in msg
    assert bad_queries in msg


def test_eval_run_duplicate_ids_friendly_error(tmp_path):
    """A queries.yaml that exists but has duplicate ids → load_eval_set raises ValueError;
    surface it as a friendly SystemExit, not a raw traceback. Trips before DB/LLM work."""
    queries = tmp_path / "queries.yaml"
    queries.write_text(
        "queries:\n"
        "  - id: dup\n"
        "    question: q1\n"
        "    content_type: email\n"
        "  - id: dup\n"
        "    question: q2\n"
        "    content_type: email\n"
    )
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    with pytest.raises(SystemExit) as exc_info:
        main(["eval", "run", "--queries", str(queries), "--corpus", str(corpus)])
    msg = str(exc_info.value.code)
    assert "could not load eval set" in msg
    assert "duplicate query ids" in msg


def test_eval_run_provider_failure_friendly_error(tmp_path, monkeypatch):
    """A ProviderError raised while building the LLM (or inside run_eval) surfaces as a friendly
    SystemExit, not a raw traceback. We monkeypatch get_llm so no real provider/DB is needed; the
    path guards have already passed at this point."""
    from stoa.providers.errors import ProviderError

    queries = _write_queries(tmp_path / "queries.yaml")
    corpus = tmp_path / "corpus"
    corpus.mkdir()

    def _boom(*_a, **_k):
        raise ProviderError("bedrock unavailable")

    monkeypatch.setattr("stoa.cli.get_llm", _boom)
    with pytest.raises(SystemExit) as exc_info:
        main(["eval", "run", "--queries", queries, "--corpus", str(corpus)])
    msg = str(exc_info.value.code)
    assert "eval failed" in msg
    assert "bedrock unavailable" in msg
    assert "cleaned up" in msg


def test_parser_has_run_keep_and_reuse_flags():
    parser = build_parser()
    ns = parser.parse_args(["eval", "run", "--keep-brain", "--reuse-brain"])
    assert ns.keep_brain is True
    assert ns.reuse_brain is True
    # default off
    ns2 = parser.parse_args(["eval", "run"])
    assert ns2.keep_brain is False and ns2.reuse_brain is False


def test_parser_has_compare_reuse_and_ingest_mode():
    parser = build_parser()
    ns = parser.parse_args(["eval", "compare", "--reuse-brain", "--ingest-mode", "double"])
    assert ns.reuse_brain is True
    assert ns.ingest_mode == "double"
    # default
    ns2 = parser.parse_args(["eval", "compare"])
    assert ns2.ingest_mode == "auto" and ns2.reuse_brain is False


from contextlib import contextmanager

import stoa.cli as cli_mod
import stoa.eval.corpus as corpus_mod
import stoa.eval.run as run_mod
from stoa.providers.llm import FakeLLM


def _tiny_corpus_and_queries(tmp_path):
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle. It builds widgets in Seattle.")
    queries = tmp_path / "q.yaml"
    queries.write_text(
        "seed_k: 8\nqueries:\n"
        "  - id: q1\n    question: Where is Acme based?\n    content_type: narrative\n"
        "    relevant_source_ids: [acme.md]\n    expected_answer_points: [Seattle]\n"
        "    must_cite: true\n"
    )
    return str(corpus), str(queries)


def _extraction():
    return ('{"entities": [{"name": "Acme", "type": "org", "summary": "s"}], '
            '"relationships": [], "claims": [{"entity": "Acme", "text": "Acme is in Seattle"}]}')


def _wire_fakes(monkeypatch, db_session):
    """Patch get_llm → cycling FakeLLM; session_scope → yields db_session; spy ingest at both sites."""
    monkeypatch.setattr(cli_mod, "get_llm",
                        lambda s: FakeLLM(responses=[_extraction(), _extraction(),
                                                     "Acme is based in Seattle [1].",
                                                     "Acme is based in Seattle [1]."]))

    @contextmanager
    def _scope(_factory):
        yield db_session
    monkeypatch.setattr(cli_mod, "session_scope", _scope)
    monkeypatch.setattr(cli_mod, "make_session_factory", lambda s: None)

    calls = {"ingests": 0}
    real = corpus_mod.ingest_corpus

    def _spy(**kw):
        calls["ingests"] += 1
        return real(**kw)
    monkeypatch.setattr(corpus_mod, "ingest_corpus", _spy)
    monkeypatch.setattr(run_mod, "ingest_corpus", _spy)
    return calls


def test_compare_auto_single_ingests_once(tmp_path, monkeypatch, db_session):
    """auto mode + retrieval-only arms → ONE ingest_corpus call, two scored arms."""
    corpus, queries = _tiny_corpus_and_queries(tmp_path)
    calls = _wire_fakes(monkeypatch, db_session)
    rc = cli_mod.main(["eval", "compare", "--queries", queries, "--corpus", corpus,
                       "--hybrid-a", "off", "--hybrid-b", "on", "--ingest-mode", "auto"])
    assert rc == 0
    assert calls["ingests"] == 1   # single-ingest: one brain, both arms


def test_compare_double_mode_ingests_twice(tmp_path, monkeypatch, db_session):
    """--ingest-mode double forces a rebuild per arm → two ingests."""
    corpus, queries = _tiny_corpus_and_queries(tmp_path)
    calls = _wire_fakes(monkeypatch, db_session)
    rc = cli_mod.main(["eval", "compare", "--queries", queries, "--corpus", corpus,
                       "--hybrid-a", "off", "--hybrid-b", "on", "--ingest-mode", "double"])
    assert rc == 0
    assert calls["ingests"] == 2


def test_eval_provider_error_message_honest_for_non_keep(tmp_path, monkeypatch):
    """A provider outage on a plain run says the brain was cleaned up (true — it's torn down/rolled back)."""
    from stoa.providers.errors import ProviderError
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "a.md").write_text("hello")
    queries = tmp_path / "q.yaml"; queries.write_text("seed_k: 8\nqueries: []\n")
    def _boom(_settings):
        raise ProviderError("bedrock down")
    monkeypatch.setattr(cli_mod, "get_llm", _boom)
    with pytest.raises(SystemExit) as exc:
        cli_mod.main(["eval", "run", "--queries", str(queries), "--corpus", str(corpus)])
    msg = str(exc.value.code)
    assert "eval failed" in msg
    assert "cleaned up" in msg


def test_parser_has_chunk_flags_on_run_and_compare():
    parser = build_parser()
    ns = parser.parse_args(["eval", "run", "--chunk-tokens", "768", "--chunk-overlap", "100"])
    assert ns.chunk_tokens == 768 and ns.chunk_overlap == 100
    ns2 = parser.parse_args(["eval", "compare", "--chunk-tokens-a", "512", "--chunk-tokens-b", "768"])
    assert ns2.chunk_tokens_a == 512 and ns2.chunk_tokens_b == 768
    ns3 = parser.parse_args(["eval", "run"])
    assert ns3.chunk_tokens is None and ns3.chunk_overlap is None


def test_eval_ppr_flags_parse():
    from stoa.cli import build_parser
    parser = build_parser()
    ns = parser.parse_args(["eval", "run", "--queries", "q.yaml", "--corpus", "c", "--ppr", "on"])
    assert ns.ppr == "on"
    ns2 = parser.parse_args(["eval", "compare", "--queries", "q.yaml", "--corpus", "c",
                             "--ppr-a", "off", "--ppr-b", "on"])
    assert ns2.ppr_a == "off" and ns2.ppr_b == "on"


def test_eval_gate_flags_parse():
    from stoa.cli import build_parser
    parser = build_parser()
    ns = parser.parse_args(["eval", "run", "--queries", "q.yaml", "--corpus", "c", "--gate", "off"])
    assert ns.gate == "off"
    ns2 = parser.parse_args(["eval", "compare", "--queries", "q.yaml", "--corpus", "c",
                             "--gate-a", "off", "--gate-b", "on"])
    assert ns2.gate_a == "off" and ns2.gate_b == "on"


def test_compare_chunk_diff_forces_double_ingest(tmp_path, monkeypatch, db_session):
    """A --chunk-tokens-a/-b difference auto-classifies as double-ingest (2 ingests)."""
    corpus, queries = _tiny_corpus_and_queries(tmp_path)   # reuse the existing helper in this file
    calls = _wire_fakes(monkeypatch, db_session)           # reuse the existing helper in this file
    rc = cli_mod.main(["eval", "compare", "--queries", queries, "--corpus", corpus,
                       "--chunk-tokens-a", "256", "--chunk-tokens-b", "512", "--ingest-mode", "auto"])
    assert rc == 0
    assert calls["ingests"] == 2   # chunk diff → double-ingest


def test_forced_single_with_chunk_diff_warns_confounded(tmp_path, monkeypatch, db_session, capsys):
    """Forcing --ingest-mode single while arms differ on chunk size must LOUDLY warn (no silent
    confounded A/B), and still run as single (1 ingest)."""
    corpus, queries = _tiny_corpus_and_queries(tmp_path)
    calls = _wire_fakes(monkeypatch, db_session)
    rc = cli_mod.main(["eval", "compare", "--queries", queries, "--corpus", corpus,
                       "--chunk-tokens-a", "256", "--chunk-tokens-b", "512", "--ingest-mode", "single"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "CONFOUNDED" in out
    assert calls["ingests"] == 1   # forced single still ingests once (the escape hatch holds)


def test_eval_run_reports_cost_latency_gate(tmp_path, monkeypatch, db_session, capsys):
    """`eval run --baseline` runs the cost/latency gate and prints its verdict (FakeLLM → 0 cost,
    so it passes). Proves the gate is wired into the CLI exit path."""
    corpus, queries = _tiny_corpus_and_queries(tmp_path)
    _wire_fakes(monkeypatch, db_session)
    # write a baseline first so --baseline has something to gate against
    baseline = tmp_path / "baseline.json"
    rc0 = cli_mod.main(["eval", "run", "--queries", queries, "--corpus", corpus,
                        "--save-baseline", str(baseline)])
    assert rc0 == 0
    assert baseline.exists()
    # now gate against it — cost/latency gate must run and print its verdict
    _wire_fakes(monkeypatch, db_session)   # re-wire (fresh FakeLLM queue + ingest spy)
    rc = cli_mod.main(["eval", "run", "--queries", queries, "--corpus", corpus,
                       "--baseline", str(baseline)])
    out = capsys.readouterr().out
    assert "cost/latency gate" in out.lower()
    assert "/query (derived est.; not gated)" in out   # derived dollar view printed (non-gating)
    assert rc == 0   # FakeLLM cost is 0 → within budget → all gates pass


def test_eval_provider_error_message_honest_for_reuse(tmp_path, monkeypatch):
    """A provider outage on a --reuse-brain run must NOT falsely claim the brain was cleaned up;
    it must say a reused brain (if any) is left in place / a freshly-ingested one was rolled back."""
    from stoa.providers.errors import ProviderError
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "a.md").write_text("hello")
    queries = tmp_path / "q.yaml"; queries.write_text("seed_k: 8\nqueries: []\n")
    def _boom(_settings):
        raise ProviderError("bedrock down")
    monkeypatch.setattr(cli_mod, "get_llm", _boom)
    with pytest.raises(SystemExit) as exc:
        cli_mod.main(["eval", "run", "--reuse-brain", "--queries", str(queries), "--corpus", str(corpus)])
    msg = str(exc.value.code)
    assert "eval failed" in msg
    assert "cleaned up" not in msg            # must NOT make the false claim
    assert "left in place" in msg or "rolled back" in msg
