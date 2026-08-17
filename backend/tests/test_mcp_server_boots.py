def test_build_mcp_server_registers_five_tools():
    from stoa.mcp.server import build_mcp_server
    from stoa.api import deps

    mcp = build_mcp_server(settings=deps._settings, session_factory=None, providers=None)
    # FastMCP exposes registered tools via the tool manager; assert the lean-5 surface.
    import anyio
    tools = anyio.run(mcp.list_tools)
    names = {t.name for t in tools}
    assert names == {
        "stoa_ask", "stoa_list_brains", "stoa_lookup_entity",
        "stoa_ingest_document", "stoa_ingest_status",
    }
