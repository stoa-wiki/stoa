from stoa.cli import build_parser


def test_lint_and_prune_commands_parse():
    p = build_parser()
    assert p.parse_args(["lint", "B1"]).command == "lint"
    ns = p.parse_args(["prune", "B1", "--yes"])
    assert ns.command == "prune" and ns.yes is True
    # default prune is interactive (no --yes)
    assert p.parse_args(["prune", "B1"]).yes is False
