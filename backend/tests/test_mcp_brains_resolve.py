import pytest


def _mk(db_session, name, owner_id=None):
    from stoa.models import Brain
    b = Brain(name=name, owner_id=owner_id); db_session.add(b); db_session.flush()
    return b


def test_resolve_by_exact_id(db_session):
    from stoa.mcp.brains import resolve_brain
    from stoa.auth.identity import resolve_none
    b = _mk(db_session, "research")
    got = resolve_brain(db_session, resolve_none(), str(b.id), None)
    assert got.id == b.id


def test_resolve_by_unique_name(db_session):
    from stoa.mcp.brains import resolve_brain
    from stoa.auth.identity import resolve_none
    b = _mk(db_session, "research")
    assert resolve_brain(db_session, resolve_none(), "research", None).id == b.id


def test_ambiguous_name_errors_with_candidates(db_session):
    from stoa.mcp.brains import resolve_brain
    from stoa.mcp.errors import MCPToolError
    from stoa.auth.identity import resolve_none
    _mk(db_session, "notes"); _mk(db_session, "notes")
    with pytest.raises(MCPToolError) as e:
        resolve_brain(db_session, resolve_none(), "notes", None)
    assert "notes" in str(e.value)  # names the ambiguity + tells the agent to use an id


def test_omitted_defaults_to_sole_visible_brain(db_session):
    from stoa.mcp.brains import resolve_brain
    from stoa.auth.identity import resolve_none
    b = _mk(db_session, "only")
    assert resolve_brain(db_session, resolve_none(), None, None).id == b.id


def test_omitted_with_many_errors(db_session):
    from stoa.mcp.brains import resolve_brain
    from stoa.mcp.errors import MCPToolError
    from stoa.auth.identity import resolve_none
    _mk(db_session, "a"); _mk(db_session, "b")
    with pytest.raises(MCPToolError):
        resolve_brain(db_session, resolve_none(), None, None)


def test_unknown_name_errors(db_session):
    from stoa.mcp.brains import resolve_brain
    from stoa.mcp.errors import MCPToolError
    from stoa.auth.identity import resolve_none
    _mk(db_session, "a")
    with pytest.raises(MCPToolError):
        resolve_brain(db_session, resolve_none(), "ghost", None)


def test_resolve_fails_closed_when_identity_row_missing(db_session):
    # A non-none (token) caller whose identity row does NOT exist must NOT collapse to the
    # implicit owner / NULL-owner brains — it must raise (fail-closed), not silently list local brains.
    from stoa.mcp.brains import resolve_brain
    from stoa.mcp.errors import MCPToolError
    from stoa.auth.identity import Identity
    from stoa.models import Brain
    _mk(db_session, "local-brain")  # a NULL-owner brain that would leak if it fell open
    ghost = Identity(subject="oidc|ghost-no-row", email="g@x.io", is_owner=False, source="token")
    with pytest.raises(MCPToolError):
        resolve_brain(db_session, ghost, None, None)
