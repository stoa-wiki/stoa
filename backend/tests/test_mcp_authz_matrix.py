import uuid
import pytest


def _seed(db_session):
    from stoa.models import Identity as IdentityRow, Brain
    owner = IdentityRow(subject="oidc|owner", email="o@x.io", is_owner=True)
    other = IdentityRow(subject="oidc|other", email="e@x.io", is_owner=False)
    db_session.add_all([owner, other]); db_session.flush()
    mine = Brain(name="mine", owner_id=owner.id)
    theirs = Brain(name="theirs", owner_id=other.id)
    db_session.add_all([mine, theirs]); db_session.flush()
    return owner, other, mine, theirs


def test_cannot_ask_a_brain_you_cannot_see(db_session):
    # owner asking about `theirs` → MCPToolError not-found. The property is guarded by TWO layers
    # (defense-in-depth): resolve_brain's visible-set filter surfaces the not-found first, and
    # authorize_brain's 404 is the backstop behind it. `settings=None`/`llm=None` are safe here
    # because resolve_brain errors before answer() is ever reached. match="not found" pins the
    # assertion to the not-found message so an incidental/wrong error can't masquerade as this guard.
    from stoa.mcp import tools
    from stoa.mcp.errors import MCPToolError
    from stoa.auth.identity import Identity
    owner, other, mine, theirs = _seed(db_session)
    ident = Identity(subject="oidc|owner", email="o@x.io", is_owner=True, source="oidc")
    with pytest.raises(MCPToolError, match="not found"):
        tools.ask_tool(session=db_session, settings=None, llm=None, ident=ident,
                       question="?", brain=str(theirs.id), request=None)


def test_read_token_cannot_write(client_db, monkeypatch):
    # A read-scoped PAT on the write tool → 403 surfaced as MCPToolError (authorize_brain scope check).
    from stoa.mcp import tools
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.mcp.errors import MCPToolError
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    # monkeypatch.setattr auto-reverts auth_mode to "none" at teardown, so no manual reset (which
    # would leak if an assertion raised first) is needed.
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|w", email="w@x.io", is_owner=True); s.add(me); s.commit()
    b = Brain(name="research", owner_id=me.id); s.add(b); s.commit()
    raw, _ = mint_token(s, me.id, name="ro", scope="read"); s.commit()
    s.close()
    s2 = client_db._stoa_session_factory()
    ident, req = identity_and_request_for(deps._settings, s2, bearer=raw)
    # match="read-only" pins to authorize_brain's scope-403 ("...(This token is read-only.)") so an
    # incidental error (e.g. a None deref if the check ran too late) can't false-pass this guard.
    with pytest.raises(MCPToolError, match="read-only"):
        tools.ingest_document_tool(session=s2, settings=deps._settings, providers=None,
                                   session_factory=client_db._stoa_session_factory, ident=ident,
                                   content="x", file_uri=None, title="t", brain="research",
                                   source_note=None, request=req)
    s2.close()


def test_ingest_status_uniform_not_found_no_existence_oracle(client_db, monkeypatch):
    # Red-team F4 (cross-tenant existence oracle). ingest_status_tool must return the SAME error for
    # BOTH not-found cases so a caller can't confirm a job UUID maps to a real job in another tenant:
    #   (a) the UUID belongs to no job at all                  → "not found"
    #   (b) the UUID is a REAL job in a brain the caller can't see → "not found" (NOT a distinct msg)
    # The HTTP twin (deps.require_job) already returns an identical "job not found" for both; this
    # asserts the MCP tool holds the same discipline. This is a SECURITY PARITY property, so we assert
    # message EQUALITY (msg_real_unseen == msg_nonexistent) — a future regression that re-splits the
    # two messages (the pre-fix "Cannot access that job (job not found)." vs "Job not found.") fails HERE.
    from stoa.mcp import tools
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.mcp.errors import MCPToolError
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain, IngestJob
    # oidc mode so both identities resolve to REAL owner_ids (not the none-mode implicit owner);
    # monkeypatch.setattr auto-reverts auth_mode to "none" at teardown.
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    owner_a = IdentityRow(subject="oidc|a", email="a@x.io", is_owner=True)
    caller_b = IdentityRow(subject="oidc|b", email="b@x.io", is_owner=False)
    s.add_all([owner_a, caller_b]); s.commit()
    # A's brain + a REAL ingest job on it. B owns their own brain but has NO access to A's.
    a_brain = Brain(name="a-brain", owner_id=owner_a.id)
    b_brain = Brain(name="b-brain", owner_id=caller_b.id)
    s.add_all([a_brain, b_brain]); s.commit()
    a_job = IngestJob(brain_id=a_brain.id, kind="analyze", status="running", stage="extract")
    s.add(a_job); s.commit()
    real_job_id = str(a_job.id)
    # B's PAT (scoped to nothing beyond B's own identity → resolves to B's real owner_id).
    raw, _ = mint_token(s, caller_b.id, name="b-tok", scope="read"); s.commit()
    s.close()

    s2 = client_db._stoa_session_factory()
    ident_b, req_b = identity_and_request_for(deps._settings, s2, bearer=raw)

    # (b) B polls A's REAL job — real-but-unseen. Must NOT reveal it exists.
    with pytest.raises(MCPToolError) as exc_real_unseen:
        tools.ingest_status_tool(session=s2, ident=ident_b, job_id=real_job_id,
                                 brain=None, request=req_b)
    msg_real_unseen = str(exc_real_unseen.value)

    # (a) B polls a random NONEXISTENT job id.
    nonexistent_id = str(uuid.uuid4())
    with pytest.raises(MCPToolError) as exc_nonexistent:
        tools.ingest_status_tool(session=s2, ident=ident_b, job_id=nonexistent_id,
                                 brain=None, request=req_b)
    msg_nonexistent = str(exc_nonexistent.value)
    s2.close()

    # THE security assertion: the two not-found cases are INDISTINGUISHABLE.
    assert msg_real_unseen == msg_nonexistent, (
        f"existence oracle: real-but-unseen job says {msg_real_unseen!r} but nonexistent says "
        f"{msg_nonexistent!r} — a caller can tell a cross-tenant job is real")
    # And neither variant leaks the "cannot access"/authorization wording that fingerprinted case (b).
    assert "access" not in msg_real_unseen.lower()


def test_brain_scoped_token_confined(client_db, monkeypatch):
    # A PAT scoped to brain A cannot lookup_entity in brain B (404 → MCPToolError).
    from stoa.mcp import tools
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.mcp.errors import MCPToolError
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    # monkeypatch.setattr auto-reverts auth_mode to "none" at teardown, so no manual reset needed.
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|s", email="s@x.io", is_owner=True); s.add(me); s.commit()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="a-only", scope="read", brain_scope=a.id); s.commit()
    b_id = b.id; s.close()
    s2 = client_db._stoa_session_factory()
    ident, req = identity_and_request_for(deps._settings, s2, bearer=raw)
    # CRITICAL: brain B is empty, so a bare pytest.raises(MCPToolError) would ALSO be satisfied by
    # lookup_entity's "No entity named 'anything'..." — a false-pass even if BOTH confinement layers
    # were removed. match="not found" pins to a confinement-404 message, which is absent from the
    # entity-not-found message ("No entity named ...") — so removing the confinement makes THIS test
    # fail (proven by mutation). The property is now guarded by TWO defense-in-depth layers, either of
    # which raises a "not found" message: resolve_brain confines its visible set to the token's
    # brain_scope FIRST (so B's id isn't in the visible set → "Brain '<id>' not found. Call
    # stoa_list_brains to see yours."), and authorize_brain's brain_scope-404 ("Cannot access that
    # brain (brain not found)") is the backstop behind it. Removing EITHER leaves the other, so
    # "not found" still holds; removing BOTH surfaces the entity-miss message and fails here.
    with pytest.raises(MCPToolError, match="not found") as excinfo:
        tools.lookup_entity_tool(session=s2, ident=ident, name="anything",
                                 brain=str(b_id), request=req, detail="concise")
    assert "No entity" not in str(excinfo.value)  # belt-and-suspenders: not the entity-miss path
    s2.close()


def test_list_brains_tool_confined_to_brain_scope(client_db, monkeypatch):
    # Third surface of the brain-listing leak: a PAT scoped to brain A must NOT enumerate
    # brain B via stoa_list_brains. The MCP *content* tools (ask/lookup) already re-gate through
    # authorize_brain, but list_brains_tool built its visible set with NO brain_scope intersection,
    # so it leaked ALL the owner's brain names+ids regardless of the presenting token's scope. This
    # is the MCP twin of the fixed GET /brains leak — assert the list is confined to A only.
    from stoa.mcp import tools
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    # monkeypatch.setattr auto-reverts auth_mode to "none" at teardown, so no manual reset needed.
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|ls", email="ls@x.io", is_owner=True); s.add(me); s.commit()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="a-only", scope="read", brain_scope=a.id); s.commit()
    a_id = str(a.id); b_id = str(b.id); s.close()
    s2 = client_db._stoa_session_factory()
    ident, req = identity_and_request_for(deps._settings, s2, bearer=raw)
    out = tools.list_brains_tool(session=s2, ident=ident, request=req)
    ids = {br.id for br in out.brains}
    s2.close()
    assert ids == {a_id}, f"brain-scoped PAT leaked brains beyond A: {ids}"
    assert b_id not in ids  # explicit: B (the other brain) must NOT appear


def test_resolve_brain_omitted_arg_confined_to_scope(client_db, monkeypatch):
    # Fourth surface — resolve_brain sibling-name leak. Owner of A+B, PAT scoped to A, calls a
    # tool with `brain` OMITTED. BEFORE the fix, resolve_brain built its visible set with NO
    # brain_scope confinement, saw BOTH A and B, and raised "Multiple brains available (A, B). Pass
    # `brain`..." — leaking B's NAME to a token scoped only to A (the same metadata-leak family).
    # AFTER the fix the visible set is confined to A, so resolve_brain finds exactly ONE brain and
    # resolves to A (no error). Assert: resolves to A, and B's name NEVER appears in any error/output.
    from stoa.mcp.brains import resolve_brain
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.mcp.errors import MCPToolError
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|rb1", email="rb1@x.io", is_owner=True); s.add(me); s.commit()
    a = Brain(name="alpha-brain", owner_id=me.id); b = Brain(name="beta-sibling", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="a-only", scope="read", brain_scope=a.id); s.commit()
    a_id = a.id; b_name = b.name; s.close()
    s2 = client_db._stoa_session_factory()
    ident, req = identity_and_request_for(deps._settings, s2, bearer=raw)
    # Omitted brain arg → must resolve to the scoped brain A (NOT raise "Multiple brains available").
    got = resolve_brain(s2, ident, None, req)
    assert got.id == a_id, f"scoped PAT with omitted brain should resolve to A, got {got.id}"
    # Belt-and-suspenders: the sibling name must never surface (no ambiguity error naming B).
    assert b_name != got.name
    s2.close()


def test_resolve_brain_scoped_pat_cannot_resolve_other_brain_by_id(client_db, monkeypatch):
    # An A-scoped PAT that explicitly names B's id must get a uniform
    # "not found" (B is not in the confined visible set), never resolve to B. This mirrors the
    # authorize_brain brain_scope-404 backstop, now enforced one layer earlier in resolve_brain.
    from stoa.mcp.brains import resolve_brain
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.mcp.errors import MCPToolError
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|rb2", email="rb2@x.io", is_owner=True); s.add(me); s.commit()
    a = Brain(name="alpha-brain", owner_id=me.id); b = Brain(name="beta-sibling", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="a-only", scope="read", brain_scope=a.id); s.commit()
    b_id = str(b.id); b_name = b.name; s.close()
    s2 = client_db._stoa_session_factory()
    ident, req = identity_and_request_for(deps._settings, s2, bearer=raw)
    with pytest.raises(MCPToolError, match="not found") as excinfo:
        resolve_brain(s2, ident, b_id, req)
    # The not-found message must not name B either (it echoes the passed arg — an id, not the name).
    assert b_name not in str(excinfo.value)
    s2.close()


def test_resolve_brain_unscoped_pat_omitted_still_ambiguous(client_db, monkeypatch):
    # Regression: an UNSCOPED PAT owning A+B that omits `brain` must STILL get the "Multiple brains
    # available" ambiguity error (behavior preserved for unscoped — confinement only kicks in when the
    # token carries a brain_scope). Proves the fix didn't over-confine the ordinary path.
    from stoa.mcp.brains import resolve_brain
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.mcp.errors import MCPToolError
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|rb3", email="rb3@x.io", is_owner=True); s.add(me); s.commit()
    a = Brain(name="alpha-brain", owner_id=me.id); b = Brain(name="beta-sibling", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="all", scope="read"); s.commit()  # no brain_scope
    s.close()
    s2 = client_db._stoa_session_factory()
    ident, req = identity_and_request_for(deps._settings, s2, bearer=raw)
    with pytest.raises(MCPToolError, match="Multiple brains available"):
        resolve_brain(s2, ident, None, req)
    s2.close()


def test_list_brains_tool_unscoped_lists_all(client_db, monkeypatch):
    # Regression guard for the above fix: an UNSCOPED PAT (brain_scope=None) must still see ALL the
    # owner's brains — the confinement intersects only when the token carries a brain_scope, so the
    # ordinary (unscoped) path stays byte-identical (both A and B listed).
    from stoa.mcp import tools
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|lu", email="lu@x.io", is_owner=True); s.add(me); s.commit()
    a = Brain(name="A", owner_id=me.id); b = Brain(name="B", owner_id=me.id)
    s.add_all([a, b]); s.commit()
    raw, _ = mint_token(s, me.id, name="all", scope="read"); s.commit()  # no brain_scope
    a_id = str(a.id); b_id = str(b.id); s.close()
    s2 = client_db._stoa_session_factory()
    ident, req = identity_and_request_for(deps._settings, s2, bearer=raw)
    out = tools.list_brains_tool(session=s2, ident=ident, request=req)
    ids = {br.id for br in out.brains}
    s2.close()
    assert ids == {a_id, b_id}, f"unscoped PAT should list all brains, got: {ids}"


def test_mcp_ask_stamps_actor_id(client_db, monkeypatch):
    # MCP surface parity: a query via ask_tool over a REAL PAT bearer must attribute the
    # query Event to the acting identity's row id — attribution consistent with the REST /ask path
    # (the shared actor_identity_id helper). Without the fix the MCP path called answer() WITHOUT actor_id, so a
    # query through Claude.ai/ChatGPT logged an UNATTRIBUTED Event, defeating the shared-brain audit
    # trail. Asserted via a direct session query on the Event (attribution is in-data, like the
    # REST twin test). owner_id_for resolves ident.subject → the identity row id (the actor).
    import uuid as _uuid  # noqa: F401 (kept for symmetry with the sibling REST test)
    from stoa.mcp import tools
    from stoa.auth.tokens import mint_token
    from stoa.mcp.auth import identity_and_request_for
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain, Event
    from stoa.providers.llm import FakeLLM
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|mcp-asker", email="ma@x.io", is_owner=True); s.add(me); s.commit()
    b = Brain(name="shared", owner_id=me.id); s.add(b); s.commit()
    bid, my_id = b.id, me.id
    raw, _ = mint_token(s, me.id, name="ask-tok", scope="read"); s.commit()
    s.close()

    s2 = client_db._stoa_session_factory()
    ident, req = identity_and_request_for(deps._settings, s2, bearer=raw)
    tools.ask_tool(session=s2, settings=deps._settings, llm=FakeLLM(responses=["No data yet."]),
                   ident=ident, question="who asked?", brain="shared", request=req)
    s2.commit(); s2.close()

    s3 = client_db._stoa_session_factory()
    ev = s3.query(Event).filter_by(brain_id=bid, kind="query").one()
    actor = ev.actor_id; s3.close()
    assert actor == my_id


def test_mcp_ask_none_mode_actor_none(db_session):
    # none-mode (local stdio / machine trust → no REAL actor) must not crash and leaves the
    # query Event's actor_id NULL — owner_id_for returns None for the implicit owner, so the MCP
    # path stays byte-identical to today when there is no attributable identity.
    from stoa.mcp import tools
    from stoa.auth.identity import resolve_none
    from stoa.api import deps
    from stoa.models import Brain, Event
    from stoa.providers.llm import FakeLLM
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    tools.ask_tool(session=db_session, settings=deps._settings,
                   llm=FakeLLM(responses=["No data yet."]),
                   ident=resolve_none(), question="q", brain="research", request=None)
    ev = db_session.query(Event).filter_by(brain_id=b.id, kind="query").one()
    assert ev.actor_id is None
