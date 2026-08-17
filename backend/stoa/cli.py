import argparse
import uuid
from pathlib import Path

from stoa.config import Settings
from stoa.db import make_session_factory, session_scope
from stoa.ingest.pipeline import ingest
from stoa.providers.document import get_converter
from stoa.providers.llm import get_llm
from stoa.providers.storage import get_storage
from stoa.repository import create_brain, list_brains


# Engine quality-gate thresholds.
# Deliberately generous first-cut ceilings; the first real-Bedrock run tightens the ingest ceiling
# to its observed median. Kept here (not buried in the CLI block) so the quality bar is findable.
_M1_MAX_QUERY_LLM_CALLS = 6
_M1_MAX_QUERY_OUTPUT_TOKENS = 3000
_M1_MAX_INGEST_DOC_TOKENS = 80000
_M1_JUDGE_FLOOR = 0.80   # faithfulness/coverage catastrophic floor (two-tier gate)
_M1_SLICE_THRESHOLDS = {
    ("content_type", "spec", "all_recall@k"): 0.70,
    ("content_type", "spec", "all_passage_recall@k"): 0.50,
    ("multi_hop", "multi_hop", "context_recall@k"): 0.70,
}


# functional-gate EXIT GATE — the PRE-COMMITTED bars (source of truth: stoa.eval.functional).
# Pinned here beside the _M1_* bars so both gates' thresholds are findable in one place. These ALIAS the
# source-of-truth constants in stoa.eval.functional (a below-bar result is the gate WORKING, not something
# to explain away); a drift-guard test asserts they stay equal.
from stoa.eval import functional as _sem  # noqa: E402

_FUNCTIONAL_F_OVERMERGE_MAX = _sem.F_OVERMERGE_MAX                     # hard == 0
_FUNCTIONAL_F_AUTOMERGE_PRECISION_MIN = _sem.F_AUTOMERGE_PRECISION_MIN  # hard == 1.0
_FUNCTIONAL_G2_CONTRADICTIONS_LOST_MAX = _sem.G2_CONTRADICTIONS_LOST_MAX  # hard == 0
_FUNCTIONAL_G2_CALL_REDUCTION_MIN = _sem.G2_CALL_REDUCTION_MIN         # soft/reported (>= 0.40)
_FUNCTIONAL_B1_DETECTION_MIN = _sem.B1_DETECTION_MIN                   # hard == 1.0
_FUNCTIONAL_B1_FALSE_ALARM_MAX = _sem.B1_FALSE_ALARM_MAX               # hard == 0.0
_FUNCTIONAL_A_SPAN_ACCURACY_MIN = _sem.A_SPAN_ACCURACY_MIN            # hard >= 0.90
_FUNCTIONAL_A_HALLUCINATION_CATCH_MIN = _sem.A_HALLUCINATION_CATCH_MIN  # hard >= 0.90
_FUNCTIONAL_A_FALSE_FLAG_MAX = _sem.A_FALSE_FLAG_MAX                   # hard <= 0.05
_FUNCTIONAL_C_PER_TYPE_ACCURACY_MIN = _sem.C_PER_TYPE_ACCURACY_MIN     # hard >= 0.90 (overfit guard)
_FUNCTIONAL_C_DEGRADE_PARITY_MIN = _sem.C_DEGRADE_PARITY_MIN           # hard == 1.0
_FUNCTIONAL_C_FABRICATED_DATES_MAX = _sem.C_FABRICATED_DATES_MAX       # hard == 0


def _citations_span_multiple_brains(citations) -> bool:
    """True when the citation set spans >= 2 DISTINCT non-empty brain_id (a genuine multi-brain
    answer). Keyed on brain_id, not brain_name — two same-named brains still count as two. Mirrors
    the frontend Citations.tsx trigger so the CLI and web agree on when to show brain attribution."""
    return len({c.brain_id for c in citations if c.brain_id}) >= 2


def _format_citation_line(citation, *, multi_brain: bool) -> str:
    """One printed citation line. Appends the brain (name, or id if the name is empty) ONLY on a
    multi-brain answer, so single-brain / legacy output stays the clean '[n] source_title'."""
    line = f"  [{citation.n}] {citation.source_title or citation.ref}"
    if multi_brain and (citation.brain_name or citation.brain_id):
        line += f" ({citation.brain_name or citation.brain_id})"
    return line


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="stoa", description="stoa — chat with your brain")
    sub = parser.add_subparsers(dest="command", required=True)

    cb = sub.add_parser("create-brain", help="create a new brain")
    cb.add_argument("name")
    cb.add_argument("--description", default="")

    sub.add_parser("list-brains", help="list brains")

    mcp_p = sub.add_parser("mcp", help="run the stdio MCP server (local agent clients) or export its surface manifest")
    mcp_p.add_argument("--export-manifest", metavar="PATH", default=None,
                       help="write the MCP surface manifest JSON to PATH and exit (used by the connect-doc generator)")

    ing = sub.add_parser("ingest", help="ingest a document into a brain")
    ing.add_argument("brain_id")
    ing.add_argument("file")
    ing.add_argument("--note", default="", help="what this source is")
    ing.add_argument("--no-denoise", action="store_true")
    ing.add_argument("--review", action="store_true", help="review before commit")

    ask = sub.add_parser("ask", help="ask a question against one or more brains")
    ask.add_argument("brain_id")
    ask.add_argument("question")
    ask.add_argument("--also-brain", action="append", default=[],
                     help="additional brain id(s) to include (repeatable)")
    ask.add_argument("--file-back", action="store_true", help="save the answer as a new page")
    ask.add_argument("--title", default="", help="title for the filed-back answer page")

    lint_p = sub.add_parser("lint", help="health-check a brain (read-only)")
    lint_p.add_argument("brain_id")

    prune_p = sub.add_parser("prune", help="clean up a brain (mutating; off by default)")
    prune_p.add_argument("brain_id")
    prune_p.add_argument("--yes", action="store_true",
                         help="apply all proposed changes without prompting (non-interactive)")

    exp = sub.add_parser("export", help="write a brain's portable bundle to its folder")
    exp.add_argument("brain_id")

    imp = sub.add_parser("import", help="rebuild Postgres for a brain from its on-disk bundle")
    imp.add_argument("brain_id")

    rem = sub.add_parser("reembed", help="re-embed a brain under a new embedder model")
    rem.add_argument("brain_id")
    rem.add_argument("embed_model_id", help="litellm embedder id, e.g. ollama/bge-m3")

    ev = sub.add_parser("eval", help="run the retrieval/answer-quality eval harness")
    ev_sub = ev.add_subparsers(dest="eval_command", required=True)

    ev_run = ev_sub.add_parser("run", help="measure one config against the eval set")
    ev_run.add_argument("--queries", default="eval/queries.yaml")
    ev_run.add_argument("--corpus", default="eval/corpus")
    ev_run.add_argument("--baseline", default="", help="path to baseline.json to gate against")
    ev_run.add_argument("--save-baseline", default="", help="write this run as the new baseline")
    ev_run.add_argument("--graph-depth", type=int, default=None,
                        help="override STOA_RETRIEVAL_GRAPH_DEPTH for this run")
    ev_run.add_argument("--hybrid", choices=["on", "off"], default=None,
                        help="force hybrid (semantic+keyword) retrieval on/off for this run "
                             "(default: the configured STOA_RETRIEVAL_HYBRID)")
    ev_run.add_argument("--ppr", choices=["on", "off"], default=None,
                        help="force PPR graph traversal on/off for this run (default: STOA_RETRIEVAL_PPR)")
    ev_run.add_argument("--gate", choices=["on", "off"], default=None,
                        help="force the adaptive retrieval gate on/off for this run (default: STOA_RETRIEVAL_GATE)")
    ev_run.add_argument("--reranker", default=None,
                        help="reranker model id for this run (e.g. local/ms-marco-MiniLM-L-12-v2, "
                             "bedrock/cohere.rerank-v3-5:0, or 'off'); default: no reranker")
    ev_run.add_argument("--chunk-tokens", type=int, default=None,
                        help="override STOA_CHUNK_TARGET_TOKENS for this run (re-chunks → rebuild)")
    ev_run.add_argument("--chunk-overlap", type=int, default=None,
                        help="override STOA_CHUNK_OVERLAP_TOKENS for this run")
    ev_run.add_argument("--contextual", choices=["on", "off"], default=None,
                        help="contextual retrieval (per-chunk LLM blurb) on/off for this run "
                             "(ingestion-touching → rebuild)")
    ev_run.add_argument("--content-aware", choices=["on", "off"], default=None,
                        help="content-aware genre extraction on/off for this run "
                             "(ingestion-touching → rebuild)")
    ev_run.add_argument("--seed-vector", choices=["on", "off"], default=None,
                        help="G1 vector node-seeding on/off for this run (retrieval-time; default: "
                             "STOA_RETRIEVAL_SEED_VECTOR)")
    ev_run.add_argument("--type-prior", choices=["on", "off"], default=None,
                        help="Feature F soft-prior type shortlist on/off for this run "
                             "(ingestion-touching → rebuild; default: STOA_EXTRACTION_TYPE_PRIOR)")
    ev_run.add_argument("--keep-brain", action="store_true",
                        help="don't tear down the eval brain after the run (prints its id to reuse)")
    ev_run.add_argument("--reuse-brain", action="store_true",
                        help="reuse a persisted eval brain when the corpus+ingest-code fingerprint "
                             "matches (else rebuild loudly + keep); implies --keep-brain")
    ev_run.add_argument("--external", choices=["musique", "2wiki", "multihop_rag"], default=None,
                        help="engine-gate dataset (opt-in; auto-downloaded to --external-data-dir). "
                             "Overrides --queries/--corpus when set.")
    ev_run.add_argument("--external-data-dir", default="eval/external_data",
                        help="where downloaded engine-gate datasets live (gitignored)")

    ev_gate = ev_sub.add_parser(
        "functional-gate",
        help="run the functional-gate EXIT GATE (deterministic tier; no provider) and exit 2 on "
             "any per-feature failure")
    ev_gate.add_argument("--eval-dir", default="eval",
                         help="directory holding the functional gold datasets (default: eval)")

    ev_cmp = ev_sub.add_parser("compare", help="paired A/B between two configs (McNemar)")
    ev_cmp.add_argument("--queries", default="eval/queries.yaml")
    ev_cmp.add_argument("--corpus", default="eval/corpus")
    ev_cmp.add_argument("--graph-depth-a", type=int, default=None)
    ev_cmp.add_argument("--graph-depth-b", type=int, default=None)
    ev_cmp.add_argument("--hybrid-a", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--hybrid-b", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--ppr-a", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--ppr-b", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--gate-a", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--gate-b", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--reranker-a", default=None)
    ev_cmp.add_argument("--reranker-b", default=None)
    ev_cmp.add_argument("--chunk-tokens-a", type=int, default=None)
    ev_cmp.add_argument("--chunk-tokens-b", type=int, default=None)
    ev_cmp.add_argument("--chunk-overlap-a", type=int, default=None)
    ev_cmp.add_argument("--chunk-overlap-b", type=int, default=None)
    ev_cmp.add_argument("--contextual-a", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--contextual-b", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--content-aware-a", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--content-aware-b", choices=["on", "off"], default=None)
    # G1 vector node-seeding (retrieval-time → single-ingest McNemar). The exit-gate proof:
    #   stoa eval compare --seed-vector-a on --seed-vector-b off --queries eval/queries_synonyms.yaml \
    #     --corpus eval/corpus_synonyms
    ev_cmp.add_argument("--seed-vector-a", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--seed-vector-b", choices=["on", "off"], default=None)
    # Type soft-prior toggle (ingestion-touching → double-ingest). The no-harm A/B:
    #   stoa eval compare --type-prior-a on --type-prior-b off  (on corpus_multihop)
    ev_cmp.add_argument("--type-prior-a", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--type-prior-b", choices=["on", "off"], default=None)
    ev_cmp.add_argument("--reuse-brain", action="store_true",
                        help="reuse the shared single-ingest eval brain across invocations when the "
                             "fingerprint matches (big win for repeated threshold tuning)")
    ev_cmp.add_argument("--ingest-mode", choices=["auto", "single", "double"], default="auto",
                        help="auto (default): single-ingest when arms differ only in retrieval-time "
                             "settings, double when an ingestion-touching field differs. single: "
                             "force one shared ingest (both arms); double: force a rebuild per arm")

    # Honest, un-saturatable retrieval benchmark (additive; reuses the shipped eval seams). Sibling of
    # run/compare/functional-gate. `--gen` writes the deterministic fact-graph corpus + bucketed
    # queries and exits (no DB/provider); otherwise ingest once and score closed_book/naive/stoa per
    # bucket. Judge-free by default — pass --judge-model to grade with a DIFFERENT model family.
    ev_bench = ev_sub.add_parser("bench", help="run the honest, bucketed retrieval benchmark")
    ev_bench.add_argument("--gen", action="store_true",
                          help="generate the deterministic benchmark corpus + queries, then exit "
                               "(no DB or provider needed)")
    ev_bench.add_argument("--size", default="medium",
                          help="corpus size preset for --gen (small|medium|large; default: medium)")
    ev_bench.add_argument("--seed", type=int, default=7,
                          help="deterministic generation seed for --gen (default: 7)")
    ev_bench.add_argument("--corpus", default="eval/bench_corpus",
                          help="benchmark corpus directory (default: eval/bench_corpus)")
    ev_bench.add_argument("--queries", default="eval/queries_bench.yaml",
                          help="benchmark queries YAML (default: eval/queries_bench.yaml)")
    ev_bench.add_argument("--judge-model", default="",
                          help="grade with this DIFFERENT-family judge model (e.g. "
                               "bedrock/amazon.nova-premier-v1:0); default: judge-free core metrics")
    ev_bench.add_argument("--save", default=None,
                          help="path to write the JSON bench report (report + gate) if given")

    return parser


def _parse_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise SystemExit(f"error: '{value}' is not a valid brain id")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    factory = make_session_factory(settings)

    if args.command == "mcp":
        if args.export_manifest:
            import json
            from stoa.mcp.manifest import build_surface_manifest
            Path(args.export_manifest).write_text(
                json.dumps(build_surface_manifest(), indent=2, sort_keys=False) + "\n")
            print(f"Wrote MCP surface manifest → {args.export_manifest}")
            return 0
        # `stoa mcp` → the stdio MCP server. Delegates to the existing module entrypoint, which
        # builds its own Settings + providers and runs transport="stdio" (machine-trust, no token).
        from stoa.mcp.__main__ import main as mcp_stdio_main
        mcp_stdio_main()
        return 0

    if args.command == "create-brain":
        from stoa.providers.models import default_embedder
        model, dim = default_embedder(settings)
        # Per-embedder auto-calibration (best-effort; table-first so a known embedder needs no call).
        # Skipped for the `fake` provider / empty embedder → NULL → global Settings fallback.
        from stoa.calibration import calibration_for_new_brain
        calibrated = calibration_for_new_brain(
            settings, model or "", get_llm(settings).for_embedder(model or None).embed)
        with session_scope(factory) as s:
            brain = create_brain(s, name=args.name, description=args.description,
                                 embed_model_id=model, embed_dim=dim,
                                 calibrated_thresholds=calibrated)
            s.flush()
            # Seed the domain-agnostic self-building vocabulary. Best-effort
            # embeddings (seed_entity_types nulls an embedding on failure), so an unconfigured-provider
            # CLI create still succeeds — the type rows are created and embeddings backfill on ingest.
            # (get_llm is imported at module scope; do NOT re-import here — a local import would shadow it
            # across the whole function and break the eval/ingest branches with UnboundLocalError.)
            from stoa.providers.embedder import BrainEmbedder
            from stoa.vocab import seed_entity_types
            seed_entity_types(s, brain, embed_fn=BrainEmbedder(get_llm(settings), brain).embed)
            s.flush()
            print(f"Created brain {brain.id}  ({brain.name})  embedder={model or '(default)'}")
        return 0

    if args.command == "list-brains":
        with session_scope(factory) as s:
            for b in list_brains(s):
                print(f"{b.id}  {b.name}")
        return 0

    if args.command == "ingest":
        from stoa.ingest.extract import ExtractionError
        data = Path(args.file).read_bytes()
        with session_scope(factory) as s:
            try:
                result = ingest(
                    session=s, settings=settings, storage=get_storage(settings),
                    converter=get_converter(settings), llm=get_llm(settings),
                    brain_id=_parse_uuid(args.brain_id), filename=Path(args.file).name,
                    raw_bytes=data, context_note=args.note,
                    denoise=not args.no_denoise, mode="review" if args.review else "auto",
                )
            except ExtractionError:
                raise SystemExit(
                    "error: couldn't extract a knowledge graph from this document.\n"
                    f"The configured LLM provider is '{settings.llm_provider}'. The 'fake' "
                    "provider can't do real extraction — set STOA_LLM_PROVIDER=bedrock "
                    "(with AWS credentials) and try again."
                )
            if result.committed:
                from stoa.bundle.hook import write_through_safe
                write_through_safe(s, get_storage(settings), _parse_uuid(args.brain_id),
                                   embedding_model_id=get_llm(settings).embedding_model_id,
                                   touched_node_ids=result.touched_node_ids)
            d = result.digest
            print(f"{'REVIEW (not committed)' if not result.committed else 'Ingested'}: "
                  f"{d.new_entities} new entities, {d.updated_entities} updated, "
                  f"{d.new_claims} claims, {d.contradictions} contradictions, "
                  f"{d.pages_written} pages")
        return 0

    if args.command == "ask":
        from stoa.retrieval.pipeline import answer as run_answer
        brain_ids = [_parse_uuid(args.brain_id)] + [_parse_uuid(b) for b in args.also_brain]
        with session_scope(factory) as s:
            chat = run_answer(session=s, settings=settings, llm=get_llm(settings),
                              brain_ids=brain_ids, question=args.question,
                              file_back=args.file_back, file_back_title=args.title)
            print(chat.text)
            if chat.citations:
                print("\nCitations:")
                multi_brain = _citations_span_multiple_brains(chat.citations)
                for c in chat.citations:
                    print(_format_citation_line(c, multi_brain=multi_brain))
            if chat.embedder_note:
                print(f"\nNote: {chat.embedder_note}")
        return 0

    if args.command == "lint":
        from stoa.maintenance.pipeline import run_lint
        bid = _parse_uuid(args.brain_id)
        with session_scope(factory) as s:
            report = run_lint(s, bid)
            if not report.findings:
                print("No issues found.")
            else:
                for kind, n in report.count_by_kind().items():
                    print(f"{n}x {kind}")
                for f in report.findings:
                    print(f"  - [{f.kind}] {f.detail}")
        return 0

    if args.command == "prune":
        from stoa.maintenance.pipeline import run_prune
        bid = _parse_uuid(args.brain_id)
        with session_scope(factory) as s:
            # interactive go/no-go unless --yes; prompt per finding
            def approve(res) -> bool:
                if args.yes:
                    return True
                ans = input(f"Apply {res.action} for [{res.finding.kind}] {res.finding.detail}? [y/N] ")
                return ans.strip().lower() == "y"
            result = run_prune(s, bid, approve=approve)
            if result.deleted_page_paths or result.summary()["applied"]:
                from stoa.bundle.hook import write_through_safe
                write_through_safe(s, get_storage(settings), bid,
                                   embedding_model_id=get_llm(settings).embedding_model_id,
                                   pages="all", deleted_slugs=result.deleted_slugs)
            print(f"Applied {result.summary()['applied']}, skipped {result.summary()['skipped']}.")
        return 0

    if args.command == "export":
        from stoa.bundle.export import export_full
        bid = _parse_uuid(args.brain_id)
        with session_scope(factory) as s:
            summary = export_full(s, get_storage(settings), bid,
                                  embedding_model_id=get_llm(settings).embedding_model_id)
            print(f"Exported brain {bid}: {summary.nodes} nodes, {summary.edges} edges, "
                  f"{summary.claims} claims, {summary.entity_pages_written} entity pages.")
        return 0

    if args.command == "import":
        from stoa.bundle.importer import import_brain
        bid = _parse_uuid(args.brain_id)
        with session_scope(factory) as s:
            summary = import_brain(s, get_storage(settings), get_llm(settings), bid,
                                   settings=settings)
            # B₁: surface the server-side tamper-evident-chain verdict on the CLI path too.
            if summary.history_verified:
                history_line = "\nHistory verified: the sealed event chain is internally consistent."
            else:
                where = (f" at seq {summary.history_broken_seq}"
                         if summary.history_broken_seq is not None else "")
                history_line = (f"\nWARNING: history verification FAILED{where} — "
                                f"{summary.history_detail or 'the sealed event chain does not recompute'}.")
            print(f"Imported brain {bid}: {summary.nodes} nodes, {summary.claims} claims, "
                  f"{summary.embeddings} embeddings recomputed."
                  + (f"\nWARNING: {summary.warning}" if summary.warning else "")
                  + history_line)
        return 0

    if args.command == "reembed":
        from stoa.ingest.runner import reembed_brain
        from stoa.providers.errors import ProviderError
        bid = _parse_uuid(args.brain_id)
        try:
            with session_scope(factory) as s:
                n = reembed_brain(session=s, settings=settings, llm=get_llm(settings),
                                  brain_id=bid, target_model_id=args.embed_model_id)
                print(f"Re-embedded brain {bid}: {n} vectors under {args.embed_model_id}.")
        except ProviderError as exc:
            # The re-embed transaction rolled back (atomic), so the brain keeps its prior vectors;
            # surface the provider's actionable message, not a raw traceback.
            raise SystemExit(f"error: re-embed failed — {exc}\nThe brain's existing embeddings are unchanged.")
        return 0

    if args.command == "eval":
        # functional exit gate: DETERMINISTIC tier — no provider, no eval set. Drives each feature's real
        # code against the tailored gold under --eval-dir on the CONFIGURED DB, prints the per-feature
        # PASS/FAIL readout, and exits 2 on any failure (same contract as `run --baseline`). Handled up
        # front so it never touches the --queries/--corpus validation the other eval subcommands need.
        if args.eval_command == "functional-gate":
            import tempfile
            from stoa.eval.report import render_functional_gate
            from stoa.eval.functional import RUN_EVAL_CELLS, all_passed, run_functional_gate
            from stoa.providers.storage import FilesystemStorage
            if not Path(args.eval_dir).is_dir():
                raise SystemExit(f"error: --eval-dir {args.eval_dir!r} not found or not a directory — "
                                 "run from backend/ or pass --eval-dir.")
            with tempfile.TemporaryDirectory() as _tmp, session_scope(factory) as s:
                results = run_functional_gate(session=s, storage=FilesystemStorage(root=_tmp),
                                             eval_dir=args.eval_dir)
                print(render_functional_gate(results, run_eval_cells=RUN_EVAL_CELLS))
            return 0 if all_passed(results) else 2

        # Honest retrieval benchmark: additive, reuses the shipped bench seams (corpus_gen / runner /
        # report / judge_factory) and the eval fixtures loader. Handled UP FRONT (like functional-gate)
        # so it never trips the run/compare --queries/--corpus existence guards below — bench GENERATES
        # its own corpus, and its run path loads a bench-specific queries.yaml. Core metrics are
        # judge-free by default (judge=None unless --judge-model given).
        elif args.eval_command == "bench":
            from stoa.eval.bench.corpus_gen import write_corpus
            if args.gen:
                # No DB or provider needed: generate the deterministic fact-graph corpus + bucketed
                # queries and exit. write_corpus overwrites in place and is fully seeded.
                write_corpus(args.corpus, args.queries, size=args.size, seed=args.seed)
                print(f"Wrote bench corpus → {args.corpus} (size={args.size}, seed={args.seed}); "
                      f"queries → {args.queries}")
                return 0

            import json
            from stoa.eval.bench.judge_factory import build_judge
            from stoa.eval.bench.report import render_bench_markdown, to_json
            from stoa.eval.bench.runner import run_bench
            from stoa.eval.fixtures import load_eval_set
            from stoa.providers.errors import ProviderError

            eval_set = load_eval_set(args.queries)
            # Judge verdict cache lives next to the queries file (mirrors the run/compare branch), which
            # is gitignored — not a cwd-relative dir that would litter wherever stoa is run from.
            cache_dir = str(Path(args.queries).resolve().parent / ".eval_cache")
            # Build the DB session + llm provider + Settings exactly as the run branch does: the
            # module-level Settings()/make_session_factory (top of main), session_scope(factory), and
            # get_llm(settings). A provider outage rolls back the throwaway bench brain — surface the
            # actionable message, not a raw traceback (mirrors the run/compare ProviderError handler).
            try:
                llm = get_llm(settings)
                judge = build_judge(llm, cache_dir, judge_model=args.judge_model) \
                    if args.judge_model else None
                with session_scope(factory) as s:
                    result = run_bench(session=s, settings=settings, llm=llm, judge=judge,
                                       eval_set=eval_set, corpus_dir=args.corpus)
                    print(render_bench_markdown(result.report))
                    gate = result.gate
                    print(f"\nHONESTY GATE: kept {len(gate.kept_ids)} / "
                          f"excluded {len(gate.excluded_ids)}")
                    print(f"pass_rate_by_bucket: {gate.pass_rate_by_bucket}")
                    if args.save:
                        Path(args.save).write_text(json.dumps({
                            "report": to_json(result.report),
                            "gate": {
                                "kept_ids": gate.kept_ids,
                                "excluded_ids": gate.excluded_ids,
                                "pass_rate_by_bucket": gate.pass_rate_by_bucket,
                            },
                        }, indent=2))
                        print(f"\nSaved bench report → {args.save}")
                return 0
            except ProviderError as exc:
                raise SystemExit(
                    f"error: bench failed — {exc}\n"
                    "The bench brain was rolled back with the session (cleaned up)."
                )

        import yaml
        from stoa.eval.fixtures import load_eval_set
        from stoa.eval.run import run_eval
        from stoa.eval.report import render_markdown, compare_runs
        from stoa.eval.judge import Judge
        from stoa.providers.errors import ProviderError
        from stoa.providers.models import Task

        # Up-front guards (fix 1+2): validate the operator-supplied paths exist before any DB
        # session or LLM is built, so the two most likely mistakes — wrong cwd / bad --queries /
        # bad --corpus — surface as actionable SystemExits instead of deep FileNotFoundErrors.
        # Order: queries first, then corpus (both run/compare share these args). Skip these when an
        # engine-gate `--external` dataset is requested — it supplies its own EvalSet (the override
        # below) and must not require the standard eval/queries.yaml+eval/corpus to exist.
        if not getattr(args, "external", None):
            if not Path(args.queries).is_file():
                raise SystemExit(
                    f"error: could not load eval set {args.queries!r} — file not found.\n"
                    "Run from the backend/ directory or pass --queries/--corpus explicitly."
                )
            if not Path(args.corpus).is_dir():
                raise SystemExit(
                    f"error: corpus directory {args.corpus!r} not found or not a directory — "
                    "pass --corpus or run from backend/."
                )

        # The file exists; a malformed/duplicate-id eval set still raises (ValueError/YAMLError) —
        # turn that into the same friendly message rather than a raw traceback (fix 1). When an
        # engine-gate dataset is requested we still load the default eval set first (cheap; gives a
        # sane fallback), then override it below; if the default isn't present we tolerate that.
        try:
            eval_set = load_eval_set(args.queries) if Path(args.queries).is_file() else None
        except (ValueError, yaml.YAMLError) as exc:
            raise SystemExit(
                f"error: could not load eval set {args.queries!r} — {exc}\n"
                "Run from the backend/ directory or pass --queries/--corpus explicitly."
            )

        # Engine-gate dataset override seam: when --external is set, replace the eval set with
        # a field-standard multi-hop QA dataset the user downloaded (opt-in, never committed). This
        # is the SEAM only — corpus wiring for an external set is a documented follow-up; the print
        # below is honest about that. Missing data prints a download hint and exits 2 (no crash).
        if getattr(args, "external", None):
            from stoa.eval.external import load_external_dataset
            ext = load_external_dataset(args.external, data_dir=args.external_data_dir)
            if ext is None:
                print(f"engine-gate dataset '{args.external}' not found in "
                      f"{args.external_data_dir} — see docs/eval-setup.md to download it.")
                return 2
            eval_set = ext
            print(f"engine-gate dataset '{args.external}' loaded ({len(ext.queries)} queries). "
                  f"NOTE: engine-gate corpus wiring is a documented follow-up (dataset-load seam only).")

        def _settings_with(depth=None, hybrid=None, chunk_tokens=None, chunk_overlap=None,
                           contextual=None, content_aware=None, ppr=None, gate=None,
                           seed_vector=None, type_prior=None):
            update = {}
            if depth is not None:
                update["retrieval_graph_depth"] = depth
            if hybrid is not None:
                update["retrieval_hybrid"] = (hybrid == "on")
            if ppr is not None:
                update["retrieval_ppr"] = (ppr == "on")
            if gate is not None:
                update["retrieval_gate"] = (gate == "on")
            if chunk_tokens is not None:
                update["chunk_target_tokens"] = chunk_tokens
            if chunk_overlap is not None:
                update["chunk_overlap_tokens"] = chunk_overlap
            if contextual is not None:
                update["contextual_retrieval"] = (contextual == "on")
            if content_aware is not None:
                update["content_aware_extraction"] = (content_aware == "on")
            # G1 vector node-seeding (RETRIEVAL-time → single-ingest A/B) + F soft-prior toggle
            # (INGESTION-touching → double-ingest A/B). Both map to their Settings field.
            if seed_vector is not None:
                update["retrieval_seed_vector"] = (seed_vector == "on")
            if type_prior is not None:
                update["extraction_type_prior"] = (type_prior == "on")
            return settings.model_copy(update=update) if update else settings

        def _reranker(v):
            """'off'/'' / None → no reranker; any other string is a model id."""
            return "" if (v is None or v in ("off", "")) else v

        def _eff_label(depth=None, hybrid=None, reranker=None, chunk_tokens=None, chunk_overlap=None,
                       contextual=None, content_aware=None, ppr=None, gate=None,
                       seed_vector=None, type_prior=None):
            """Human-readable config label reflecting the EFFECTIVE settings: a CLI override when
            given, else the configured default (so a label never prints a bare 'None'). The
            reranker is per-brain (not a Settings field), so it's labelled from the CLI flag
            alone — 'off' when none is requested."""
            d = depth if depth is not None else settings.retrieval_graph_depth
            h = hybrid if hybrid is not None else ("on" if settings.retrieval_hybrid else "off")
            r = _reranker(reranker) or "off"
            ct = chunk_tokens if chunk_tokens is not None else settings.chunk_target_tokens
            co = chunk_overlap if chunk_overlap is not None else settings.chunk_overlap_tokens
            ctx = contextual if contextual is not None else ("on" if settings.contextual_retrieval else "off")
            ca = content_aware if content_aware is not None else ("on" if settings.content_aware_extraction else "off")
            p = ppr if ppr is not None else ("on" if settings.retrieval_ppr else "off")
            g = gate if gate is not None else ("on" if settings.retrieval_gate else "off")
            sv = seed_vector if seed_vector is not None else ("on" if settings.retrieval_seed_vector else "off")
            tp = type_prior if type_prior is not None else ("on" if settings.extraction_type_prior else "off")
            return (f"depth={d} hybrid={h} reranker={r} chunk={ct}/{co} ctx={ctx} ca={ca} ppr={p} gate={g} "
                    f"seed_vector={sv} type_prior={tp}")

        # Judge verdict cache lives next to the eval data (eval/.eval_cache by default), which is
        # gitignored — NOT a cwd-relative ".eval_cache" that would litter wherever stoa is run from.
        cache_dir = str(Path(args.queries).resolve().parent / ".eval_cache")

        from stoa.eval.fingerprint import compute_ingest_fingerprint, diff_components
        from stoa.eval.persist import lookup_brain, record_brain, all_entries
        from stoa.eval.arms import ArmConfig, classify_ingest_mode
        from stoa.eval.corpus import ingest_corpus, teardown_brain, CorpusResult
        from stoa.eval.run import score_arm
        from stoa.models import Source
        from stoa.providers.models import default_embedder

        def _fingerprint(llm, eff_settings=None):
            # The graph is built by the DESCRIBE/EXTRACT/RECONCILE tiers (pipeline.py), NOT the chat
            # tier — fingerprint exactly those so a per-task model swap can't slip past --reuse-brain.
            # Take per-arm effective settings so an arm's chunk sizing is part of its fingerprint
            # (a reused brain at a different chunk size must be invalidated → rebuild).
            s = eff_settings or settings
            model, _ = default_embedder(s)
            return compute_ingest_fingerprint(
                args.corpus, llm_provider=s.llm_provider,
                describe_model_id=llm.for_task(Task.DESCRIBE).inference_model_id,
                extract_model_id=llm.for_task(Task.EXTRACT).inference_model_id,
                reconcile_model_id=llm.for_task(Task.RECONCILE).inference_model_id,
                embed_model_id=model,
                chunk_target_tokens=s.chunk_target_tokens,
                chunk_overlap_tokens=s.chunk_overlap_tokens,
                contextual_enabled=s.contextual_retrieval,
                content_aware_extraction=s.content_aware_extraction,
                extraction_span=s.extraction_span,
                extraction_valid_time=s.extraction_valid_time,
                extraction_type_prior=s.extraction_type_prior)

        def _ingest_or_reuse(session, llm, reuse: bool, eff_settings=None):
            """Return (CorpusResult, reused: bool). On --reuse-brain, look up by fingerprint; reuse
            on a hit, else rebuild loudly + record. Honest one-line logs (no silent path). The
            arm's effective settings drive BOTH the fingerprint and the ingest, so the built/reused
            brain reflects the arm's chunk sizing."""
            s_eff = eff_settings or settings
            fp = _fingerprint(llm, s_eff)
            if reuse:
                bid = lookup_brain(session, cache_dir, fp.digest)
                if bid is not None:
                    print(f"reusing eval brain {bid} (fingerprint match)")
                    res = CorpusResult(brain_id=bid)
                    for src in session.query(Source).filter_by(brain_id=bid).all():
                        res.source_id_by_label[src.title] = str(src.id)
                    return res, True
                # Honest stale reason: when there's exactly one prior entry, the miss can only be
                # against it, so name the differing component(s). With 0 or many priors we can't
                # attribute the miss to a single entry — keep the generic notice.
                entries = all_entries(cache_dir)
                if len(entries) == 1:
                    prior = next(iter(entries.values())).get("components", {})
                    changed = diff_components(fp.components, prior)
                    detail = ", ".join(changed) if changed else "unknown"
                    print(f"eval brain STALE — changed: {detail} — rebuilding")
                else:
                    print("eval brain STALE or absent (corpus/ingest-code/model changed) — rebuilding")
            res = ingest_corpus(session=session, settings=s_eff, llm=llm, corpus_dir=args.corpus)
            session.flush()
            if reuse:
                record_brain(cache_dir, fp.digest, res.brain_id, fp.components)
            return res, False

        def _print_compare(rep_a, rep_b):
            diff = compare_runs(rep_a, rep_b)
            print(render_markdown(rep_a)); print(); print(render_markdown(rep_b))
            print(f"\nPaired A/B: B fixed {diff['b_fixed']}, broke {diff['b_broke']} "
                  f"(n={diff['n_compared']}, McNemar p={diff['p_value']:.4f})")
            print(f"  fixed: {diff['fixed_query_ids']}")
            print(f"  broke: {diff['broke_query_ids']}")

        # Wrap the LLM build + the actual run/compare execution: a provider outage (Bedrock down,
        # throttling that exhausts retries, judge failure) rolls back the throwaway brain — surface
        # the provider's actionable message, not a raw traceback (fix 3; mirrors `reembed`).
        try:
            llm = get_llm(settings)
            if args.eval_command == "run":
                judge = Judge(llm=llm.for_task(Task.CHAT), cache_dir=cache_dir)
                keep = args.keep_brain or args.reuse_brain   # --reuse-brain implies --keep-brain
                with session_scope(factory) as s:
                    if args.reuse_brain:
                        eff = _settings_with(args.graph_depth, args.hybrid, chunk_tokens=args.chunk_tokens, chunk_overlap=args.chunk_overlap, contextual=args.contextual, content_aware=args.content_aware, ppr=args.ppr, gate=args.gate, seed_vector=args.seed_vector, type_prior=args.type_prior)
                        corpus, reused = _ingest_or_reuse(s, llm, True, eff)
                        report = score_arm(session=s, settings=eff,
                                           llm=llm, judge=judge, eval_set=eval_set, corpus=corpus,
                                           config_label=_eff_label(args.graph_depth, args.hybrid, args.reranker, chunk_tokens=args.chunk_tokens, chunk_overlap=args.chunk_overlap, contextual=args.contextual, content_aware=args.content_aware, ppr=args.ppr, gate=args.gate, seed_vector=args.seed_vector, type_prior=args.type_prior),
                                           reranker_override=_reranker(args.reranker) or "off")
                        print(f"kept eval brain {corpus.brain_id}")
                    else:
                        report = run_eval(session=s, settings=_settings_with(args.graph_depth, args.hybrid, chunk_tokens=args.chunk_tokens, chunk_overlap=args.chunk_overlap, contextual=args.contextual, content_aware=args.content_aware, ppr=args.ppr, gate=args.gate, seed_vector=args.seed_vector, type_prior=args.type_prior),
                                          llm=llm, judge=judge, eval_set=eval_set, corpus_dir=args.corpus,
                                          config_label=_eff_label(args.graph_depth, args.hybrid, args.reranker, chunk_tokens=args.chunk_tokens, chunk_overlap=args.chunk_overlap, contextual=args.contextual, content_aware=args.content_aware, ppr=args.ppr, gate=args.gate, seed_vector=args.seed_vector, type_prior=args.type_prior),
                                          reranker_model=_reranker(args.reranker), keep_brain=keep)
                        if keep:
                            print("kept eval brain (see list-brains)")
                    print(render_markdown(report))
                    # Derived dollar view — display only, never gated. Opus 4.8 $5/$25
                    # per 1M as the default price map; the gate ceilings are token/call counts.
                    from stoa.eval.usage import estimate_cost_usd, UsageTotals
                    _agg = report.aggregate()
                    def _safe_int(x):
                        return int(x) if isinstance(x, (int, float)) and x == x else 0  # x==x is False for NaN
                    _q = UsageTotals(input_tokens=_safe_int(_agg.get("query_input_tokens")),
                                     output_tokens=_safe_int(_agg.get("query_output_tokens")))
                    print(f"\n~${estimate_cost_usd(_q, input_per_mtok=5.0, output_per_mtok=25.0):.5f}"
                          f"/query (derived est.; not gated)")
                    if args.save_baseline:
                        from stoa.eval.baseline import save_baseline
                        save_baseline(report, args.save_baseline)
                        print(f"\nSaved baseline → {args.save_baseline}")
                    if args.baseline:
                        from stoa.eval.baseline import load_baseline, correctness_gate, regression_gate, cost_latency_gate, judge_floor_gate
                        base = load_baseline(args.baseline)
                        # Absolute gates (budget + per-slice floors) — baseline-independent; piggyback on the --baseline "verdict" run.
                        cg = correctness_gate(report, base, slice_thresholds=_M1_SLICE_THRESHOLDS)
                        rg = regression_gate(report, base)
                        clg = cost_latency_gate(report, max_query_llm_calls=_M1_MAX_QUERY_LLM_CALLS,
                                                max_query_output_tokens=_M1_MAX_QUERY_OUTPUT_TOKENS,
                                                max_ingest_doc_tokens=_M1_MAX_INGEST_DOC_TOKENS)
                        jfg = judge_floor_gate(report, floor=_M1_JUDGE_FLOOR)
                        for g, name in ((cg, "correctness"), (rg, "regression"),
                                        (clg, "cost/latency"), (jfg, "judge-floor")):
                            print(f"\n{name} gate: {'PASS' if g.passed else 'FAIL'}")
                            for v in g.violations:
                                print(f"  - {v}")
                        return 0 if (cg.passed and rg.passed and clg.passed and jfg.passed) else 2
                return 0

            if args.eval_command == "compare":
                judge = Judge(llm=llm.for_task(Task.CHAT), cache_dir=cache_dir)
                arm_a = ArmConfig(graph_depth=args.graph_depth_a,
                                  hybrid=(args.hybrid_a == "on") if args.hybrid_a else None,
                                  reranker=_reranker(args.reranker_a),
                                  chunk_target_tokens=args.chunk_tokens_a,
                                  chunk_overlap_tokens=args.chunk_overlap_a,
                                  contextual_enabled=(args.contextual_a == "on") if args.contextual_a else None,
                                  content_aware_extraction=(args.content_aware_a == "on") if args.content_aware_a else None,
                                  ppr_enabled=(args.ppr_a == "on") if args.ppr_a else None,
                                  gate_enabled=(args.gate_a == "on") if args.gate_a else None,
                                  seed_vector=(args.seed_vector_a == "on") if args.seed_vector_a else None,
                                  extraction_type_prior=(args.type_prior_a == "on") if args.type_prior_a else None)
                arm_b = ArmConfig(graph_depth=args.graph_depth_b,
                                  hybrid=(args.hybrid_b == "on") if args.hybrid_b else None,
                                  reranker=_reranker(args.reranker_b),
                                  chunk_target_tokens=args.chunk_tokens_b,
                                  chunk_overlap_tokens=args.chunk_overlap_b,
                                  contextual_enabled=(args.contextual_b == "on") if args.contextual_b else None,
                                  content_aware_extraction=(args.content_aware_b == "on") if args.content_aware_b else None,
                                  ppr_enabled=(args.ppr_b == "on") if args.ppr_b else None,
                                  gate_enabled=(args.gate_b == "on") if args.gate_b else None,
                                  seed_vector=(args.seed_vector_b == "on") if args.seed_vector_b else None,
                                  extraction_type_prior=(args.type_prior_b == "on") if args.type_prior_b else None)
                if args.ingest_mode == "single":
                    mode, reason = "single", "forced via --ingest-mode single"
                    # Honest "no silent failures": forcing single when the arms differ on an
                    # ingestion-touching dim (e.g. chunk size) scores arm B against arm A's brain —
                    # a CONFOUNDED A/B. Still classify and warn loudly; the operator keeps the
                    # escape hatch but is told the result is invalid.
                    natural, why = classify_ingest_mode([arm_a, arm_b])
                    if natural == "double":
                        print(f"WARNING: --ingest-mode single forced, but {why} — arm B is scored "
                              f"against arm A's brain; this A/B is CONFOUNDED (use auto/double to fix).")
                elif args.ingest_mode == "double":
                    mode, reason = "double", "forced via --ingest-mode double"
                else:
                    mode, reason = classify_ingest_mode([arm_a, arm_b])
                print(f"ingest mode: {mode} — {reason}")
                label_a = f"A:{_eff_label(args.graph_depth_a, args.hybrid_a, args.reranker_a, chunk_tokens=args.chunk_tokens_a, chunk_overlap=args.chunk_overlap_a, contextual=args.contextual_a, content_aware=args.content_aware_a, ppr=args.ppr_a, gate=args.gate_a, seed_vector=args.seed_vector_a, type_prior=args.type_prior_a)}"
                label_b = f"B:{_eff_label(args.graph_depth_b, args.hybrid_b, args.reranker_b, chunk_tokens=args.chunk_tokens_b, chunk_overlap=args.chunk_overlap_b, contextual=args.contextual_b, content_aware=args.content_aware_b, ppr=args.ppr_b, gate=args.gate_b, seed_vector=args.seed_vector_b, type_prior=args.type_prior_b)}"

                if mode == "single":
                    with session_scope(factory) as s:
                        # single-ingest is only chosen when the arms agree on ingestion-touching
                        # dims, so arm A's effective (chunk) settings equal arm B's — use them for
                        # the one shared ingest.
                        eff_a = _settings_with(args.graph_depth_a, args.hybrid_a, chunk_tokens=args.chunk_tokens_a, chunk_overlap=args.chunk_overlap_a, contextual=args.contextual_a, content_aware=args.content_aware_a, ppr=args.ppr_a, gate=args.gate_a, seed_vector=args.seed_vector_a, type_prior=args.type_prior_a)
                        corpus, reused = _ingest_or_reuse(s, llm, args.reuse_brain, eff_a)
                        rep_a = score_arm(session=s, settings=eff_a,
                                          llm=llm, judge=judge, eval_set=eval_set, corpus=corpus,
                                          config_label=label_a, reranker_override=_reranker(args.reranker_a) or "off")
                        rep_b = score_arm(session=s, settings=_settings_with(args.graph_depth_b, args.hybrid_b, chunk_tokens=args.chunk_tokens_b, chunk_overlap=args.chunk_overlap_b, contextual=args.contextual_b, content_aware=args.content_aware_b, ppr=args.ppr_b, gate=args.gate_b, seed_vector=args.seed_vector_b, type_prior=args.type_prior_b),
                                          llm=llm, judge=judge, eval_set=eval_set, corpus=corpus,
                                          config_label=label_b, reranker_override=_reranker(args.reranker_b) or "off")
                        if not (args.reuse_brain or reused):
                            teardown_brain(s, corpus.brain_id); s.flush()
                        _print_compare(rep_a, rep_b)
                else:  # double: rebuild per arm (today's path — required when ingestion-touching)
                    with session_scope(factory) as s:
                        rep_a = run_eval(session=s, settings=_settings_with(args.graph_depth_a, args.hybrid_a, chunk_tokens=args.chunk_tokens_a, chunk_overlap=args.chunk_overlap_a, contextual=args.contextual_a, content_aware=args.content_aware_a, ppr=args.ppr_a, gate=args.gate_a, seed_vector=args.seed_vector_a, type_prior=args.type_prior_a),
                                         llm=llm, judge=judge, eval_set=eval_set, corpus_dir=args.corpus,
                                         config_label=label_a, reranker_model=_reranker(args.reranker_a))
                    with session_scope(factory) as s:
                        rep_b = run_eval(session=s, settings=_settings_with(args.graph_depth_b, args.hybrid_b, chunk_tokens=args.chunk_tokens_b, chunk_overlap=args.chunk_overlap_b, contextual=args.contextual_b, content_aware=args.content_aware_b, ppr=args.ppr_b, gate=args.gate_b, seed_vector=args.seed_vector_b, type_prior=args.type_prior_b),
                                         llm=llm, judge=judge, eval_set=eval_set, corpus_dir=args.corpus,
                                         config_label=label_b, reranker_model=_reranker(args.reranker_b))
                    _print_compare(rep_a, rep_b)
                return 0
        except ProviderError as exc:
            # Honest cleanup note: a non-keep run tears down (or rolls back) its throwaway brain, so
            # "cleaned up" is true. A --keep-brain/--reuse-brain run may PERSIST a brain — but only one
            # that was reused from a prior run survives; a brain freshly ingested in THIS failed run is
            # rolled back with the session. Don't falsely claim cleanup in the keep/reuse case.
            keep = getattr(args, "keep_brain", False) or getattr(args, "reuse_brain", False)
            note = ("A reused eval brain (if any) is left in place; a brain ingested in this failed "
                    "run was rolled back." if keep else "The brain was cleaned up.")
            raise SystemExit(f"error: eval failed — {exc}\n{note}")

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
