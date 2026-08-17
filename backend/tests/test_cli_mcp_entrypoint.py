"""The `stoa mcp` subcommand launches the stdio MCP server. We assert the CLI parses the
subcommand and dispatches into stoa.mcp.__main__.main, WITHOUT actually running a blocking stdio
loop (that's patched)."""
from unittest.mock import patch

from stoa.cli import build_parser, main


def test_mcp_subcommand_parses():
    args = build_parser().parse_args(["mcp"])
    assert args.command == "mcp"


def test_mcp_subcommand_dispatches_to_stdio_main():
    # `stoa mcp` must call the existing stdio entrypoint (stoa.mcp.__main__.main), not build the
    # HTTP app. Patch it so the test never blocks on a real stdio server.
    with patch("stoa.mcp.__main__.main") as m:
        rc = main(["mcp"])
    m.assert_called_once_with()
    assert rc == 0


def test_mcp_export_manifest_flag_parses():
    args = build_parser().parse_args(["mcp", "--export-manifest", "/tmp/m.json"])
    assert args.command == "mcp"
    assert args.export_manifest == "/tmp/m.json"
