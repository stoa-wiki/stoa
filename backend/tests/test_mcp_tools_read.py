import uuid


def test_list_brains_returns_visible(db_session):
    from stoa.mcp.tools import list_brains_tool
    from stoa.mcp.auth import _RequestShim
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain
    db_session.add_all([Brain(name="research"), Brain(name="personal")]); db_session.flush()
    # Empty-header shim = no bearer → token_brain_scope_for_request None → unconfined (none-mode).
    out = list_brains_tool(session=db_session, ident=resolve_none(), request=_RequestShim())
    names = {b.name for b in out.brains}
    assert names == {"research", "personal"}
    assert all(isinstance(b.id, str) for b in out.brains)  # ids are strings for the agent


def test_ask_returns_cited_answer(db_session, monkeypatch):
    from stoa.mcp import tools
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain
    from stoa.retrieval.schemas import ChatAnswer, Citation
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    b = Brain(name="research"); db_session.add(b); db_session.flush()

    # Stub answer() so the tool test is about SHAPE + auth, not the pipeline.
    def _fake_answer(**kw):
        return ChatAnswer(text="Revenue grew 40% [1].",
                          citations=[Citation(n=1, source_title="Q3 report", brain_name="research",
                                              ref="chunk:abc")],
                          retrieval_note="")
    monkeypatch.setattr(tools, "answer", _fake_answer)

    out = tools.ask_tool(session=db_session, settings=deps._settings, llm=FakeLLM(responses=[""]),
                         ident=resolve_none(), question="How did revenue do?", brain="research",
                         request=None)
    assert "grew 40%" in out.answer
    assert out.citations[0].n == 1 and out.citations[0].source_title == "Q3 report"


def test_lookup_entity_tool_shapes_graph(db_session):
    from stoa.mcp import tools
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain, Node, Claim
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    n = Node(brain_id=b.id, name="Acme", summary="A co."); db_session.add(n); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=n.id, text="Founded 2001.", status="active"))
    db_session.flush()
    out = tools.lookup_entity_tool(session=db_session, ident=resolve_none(),
                                   name="Acme", brain="research", request=None, detail="concise")
    assert out.entity.name == "Acme"
    assert any("Founded 2001" in c.text for c in out.claims)


def test_lookup_entity_tool_missing_errors(db_session):
    from stoa.mcp import tools
    from stoa.mcp.errors import MCPToolError
    from stoa.auth.identity import resolve_none
    from stoa.models import Brain
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    import pytest
    with pytest.raises(MCPToolError):
        tools.lookup_entity_tool(session=db_session, ident=resolve_none(),
                                 name="Ghost", brain="research", request=None, detail="concise")
