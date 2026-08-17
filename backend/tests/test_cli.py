from stoa.cli import build_parser


def test_parser_has_core_commands():
    parser = build_parser()
    # create-brain
    ns = parser.parse_args(["create-brain", "Research", "--description", "papers"])
    assert ns.command == "create-brain" and ns.name == "Research"
    # ingest
    ns = parser.parse_args(["ingest", "BRAINID", "file.pdf", "--note", "a note", "--no-denoise"])
    assert ns.command == "ingest" and ns.brain_id == "BRAINID" and ns.no_denoise is True
    # ask
    ns = parser.parse_args(["ask", "BRAINID", "what happened in 2020?"])
    assert ns.command == "ask" and ns.question == "what happened in 2020?"
    # list-brains
    assert parser.parse_args(["list-brains"]).command == "list-brains"


def test_export_and_import_commands_parse():
    from stoa.cli import build_parser
    p = build_parser()
    assert p.parse_args(["export", "BRAINID"]).command == "export"
    assert p.parse_args(["export", "BRAINID"]).brain_id == "BRAINID"
    assert p.parse_args(["import", "BRAINID"]).command == "import"
    assert p.parse_args(["import", "BRAINID"]).brain_id == "BRAINID"
