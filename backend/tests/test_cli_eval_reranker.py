from stoa.cli import build_parser


def test_eval_run_has_reranker_flag():
    args = build_parser().parse_args(["eval", "run", "--reranker", "local/x"])
    assert args.reranker == "local/x"


def test_eval_compare_has_reranker_a_b():
    args = build_parser().parse_args(
        ["eval", "compare", "--reranker-a", "off", "--reranker-b", "local/x"])
    assert args.reranker_a == "off"
    assert args.reranker_b == "local/x"
