def test_create_then_get_and_list_brain(client_db):
    r = client_db.post("/brains", json={"name": "Research", "description": "papers"})
    assert r.status_code == 201
    bid = r.json()["id"]
    assert r.json()["name"] == "Research"

    g = client_db.get(f"/brains/{bid}")
    assert g.status_code == 200 and g.json()["name"] == "Research"

    lst = client_db.get("/brains")
    assert any(b["id"] == bid for b in lst.json())


def test_create_brain_roundtrips_description(client_db):
    r = client_db.post("/brains", json={"name": "X", "description": "a CRM knowledge base"})
    assert r.status_code == 201
    bid = r.json()["id"]
    assert r.json()["description"] == "a CRM knowledge base"

    g = client_db.get(f"/brains/{bid}")
    assert g.status_code == 200 and g.json()["description"] == "a CRM knowledge base"


def test_export_then_rebuild_endpoints(client_db, tmp_path):
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM

    app = client_db._stoa_app
    storage = FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_storage_dep] = lambda: storage
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])

    # create a brain
    bid = client_db.post("/brains", json={"name": "B", "description": ""}).json()["id"]

    # export writes the bundle (even an empty brain has a manifest + empty graph files)
    er = client_db.post(f"/brains/{bid}/export")
    assert er.status_code == 200
    body = er.json()
    assert body["nodes"] == 0 and "entity_pages_written" in body

    # rebuild reimports from the bundle
    rr = client_db.post(f"/brains/{bid}/rebuild")
    assert rr.status_code == 200
    assert "nodes" in rr.json() and "embeddings" in rr.json()

    # bad brain id 404s
    assert client_db.post("/brains/not-a-uuid/export").status_code == 404

    # a well-formed UUID that doesn't exist also 404s (the get_brain(...) is None branch)
    import uuid as _uuid
    missing = str(_uuid.uuid4())
    assert client_db.post(f"/brains/{missing}/export").status_code == 404
    assert client_db.post(f"/brains/{missing}/rebuild").status_code == 404


def test_create_brain_stamps_embedder_in_response(client_db):
    # Pin settings to the fake provider so the assertion is deterministic regardless of the
    # ambient STOA_LLM_PROVIDER (the real-loop check exports STOA_LLM_PROVIDER=bedrock, which
    # would otherwise flip this red). default_embedder('fake') -> ("fake-embedding", None).
    from stoa.api import deps
    from stoa.config import Settings
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(_env_file=None, llm_provider="fake")

    r = client_db.post("/brains", json={"name": "EmbedTest"})
    assert r.status_code == 201
    body = r.json()
    assert body["embed_model_id"] == "fake-embedding"
    assert body["embed_dim"] is None


def test_reembed_endpoint_queues_job_and_swaps_embedder(client_db):
    # Settings defaults llm_provider='fake' (no STOA_LLM_PROVIDER set) so get_llm resolves to
    # FakeLLM; client_db runs background tasks synchronously under TestClient.
    r = client_db.post("/brains", json={"name": "b"})
    assert r.status_code == 201
    bid = r.json()["id"]
    resp = client_db.post(f"/brains/{bid}/reembed", json={"embed_model_id": "ollama/bge-m3"})
    assert resp.status_code == 202
    assert "job_id" in resp.json()
    # After the background job runs (synchronous under TestClient), the pin is updated.
    got = client_db.get(f"/brains/{bid}").json()
    assert got["embed_model_id"] == "ollama/bge-m3"


def test_reembed_unknown_brain_404(client_db):
    resp = client_db.post("/brains/00000000-0000-0000-0000-000000000000/reembed",
                          json={"embed_model_id": "ollama/bge-m3"})
    assert resp.status_code == 404


def test_create_brain_gate_blocks_when_no_provider_configured(client_db, monkeypatch):
    """With no usable provider (no embedder resolvable) AND no local-embedder extra, brain creation
    returns a friendly 422, not a later first-ingest failure."""
    import stoa.providers.models as pm
    from stoa.api import deps
    from stoa.config import Settings
    # Force the local-embedder extra absent so this stays deterministic (an env that HAS fastembed
    # installed would auto-select the local embedder — the success path tested below).
    monkeypatch.setattr(pm, "_fastembed_available", lambda: False)
    # An env with NO embedder-capable provider: blank region (no bedrock fallback), no keys,
    # blank ollama url, and a non-fake provider so the gate actually evaluates.
    broken = Settings(_env_file=None, llm_provider="anthropic", aws_region="",
                      ollama_base_url="", anthropic_api_key="test-anthropic-key")
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: broken
    try:
        r = client_db.post("/brains", json={"name": "b"})
        assert r.status_code == 422
        assert "provider" in r.json()["detail"].lower()
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_create_brain_anthropic_succeeds_with_local_embedder(client_db, monkeypatch):
    """An Anthropic-only user (no AWS, no Ollama) with the local-embedder extra installed can
    create a brain — the resolver auto-selects local/bge-small-en-v1.5 (384-dim, stamped lazily), so
    the old onboarding cliff (422) is gone. The brain's embedder is pinned to the local model."""
    import stoa.providers.models as pm
    from stoa.api import deps
    from stoa.config import Settings
    monkeypatch.setattr(pm, "_fastembed_available", lambda: True)   # extra present
    anthropic_only = Settings(_env_file=None, llm_provider="anthropic", aws_region="",
                              ollama_base_url="", anthropic_api_key="test-anthropic-key")
    client_db._stoa_app.dependency_overrides[deps.get_settings_dep] = lambda: anthropic_only
    try:
        r = client_db.post("/brains", json={"name": "anthropic-brain"})
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["embed_model_id"] == "local/bge-small-en-v1.5"
        assert body["embed_dim"] is None   # stamped lazily on first embed
    finally:
        client_db._stoa_app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_create_brain_succeeds_with_fake_provider(client_db):
    # the default test provider is `fake` → gate bypassed, creation works
    r = client_db.post("/brains", json={"name": "ok"})
    assert r.status_code == 201


def test_list_none_mode_never_marks_shared(client_db):
    """none-mode (no auth): every brain lists as shared=False, shared_by=None — the single-user UX
    is byte-identical; there is no "shared with me" concept without a real identity."""
    bid = client_db.post("/brains", json={"name": "Solo"}).json()["id"]
    lst = client_db.get("/brains").json()
    row = next(b for b in lst if b["id"] == bid)
    assert row["shared"] is False
    assert row["shared_by"] is None


def test_get_one_none_mode_shared_false(client_db):
    """none-mode single-brain GET: shared=False / None — there's no "shared with me" without a real
    identity (single-user UX byte-identical), same as the list."""
    bid = client_db.post("/brains", json={"name": "Solo"}).json()["id"]
    g = client_db.get(f"/brains/{bid}").json()
    assert g["shared"] is False and g["shared_by"] is None


def test_get_one_auth_on_computes_shared(client_db, monkeypatch):
    """auth-on single-brain GET now computes shared/shared_by CONSISTENTLY with the list (fix: a
    workspace consumer of get_one must not silently see shared=False on a brain shared TO the caller).
    Owned brain → shared False; a brain owned by another identity + granted → shared True + shared_by."""
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    from stoa.repository_auth import add_grant
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me_g1", email="meg1@x.io", display_name="Me", is_owner=True)
    other = IdentityRow(subject="oidc|other_g1", email="other@x.io", display_name="Owner Bee")
    s.add_all([me, other]); s.commit()
    mine = Brain(name="Mine", owner_id=me.id)
    theirs = Brain(name="Theirs", owner_id=other.id)
    s.add_all([mine, theirs]); s.commit()
    add_grant(s, theirs.id, me.id, "read"); s.commit()
    raw, _ = mint_token(s, me.id, name="all", scope="read", brain_scope=None); s.commit()
    mine_id, theirs_id, other_id = str(mine.id), str(theirs.id), str(other.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    g_mine = client_db.get(f"/brains/{mine_id}", headers=hdr)
    g_theirs = client_db.get(f"/brains/{theirs_id}", headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert g_mine.json()["shared"] is False and g_mine.json()["shared_by"] is None
    assert g_theirs.json()["shared"] is True
    assert g_theirs.json()["shared_by"] == {"id": other_id, "name": "Owner Bee"}


def test_list_auth_on_owned_vs_shared(client_db, monkeypatch):
    """auth-on: a caller's OWNED brain lists shared=False; a brain owned by ANOTHER identity but
    GRANTED to the caller lists shared=True with shared_by = the owner's {id, name}."""
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    from stoa.repository_auth import add_grant
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", display_name="Me", is_owner=True)
    other = IdentityRow(subject="oidc|other", email="other@x.io", display_name="Owner Bee")
    s.add_all([me, other]); s.commit()
    a = Brain(name="Mine", owner_id=me.id)           # caller OWNS → shared False
    b = Brain(name="Theirs", owner_id=other.id)      # other owns, granted to me → shared True
    s.add_all([a, b]); s.commit()
    add_grant(s, b.id, me.id, "read"); s.commit()
    raw, _ = mint_token(s, me.id, name="all", scope="read", brain_scope=None); s.commit()
    a_id, b_id, other_id = str(a.id), str(b.id), str(other.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    lst = client_db.get("/brains", headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    assert lst.status_code == 200
    rows = {r["id"]: r for r in lst.json()}
    assert set(rows) == {a_id, b_id}
    assert rows[a_id]["shared"] is False and rows[a_id]["shared_by"] is None
    assert rows[b_id]["shared"] is True
    assert rows[b_id]["shared_by"] == {"id": other_id, "name": "Owner Bee"}


def test_list_auth_on_shared_by_label_falls_back_to_email_then_uuid(client_db, monkeypatch):
    """The shared_by label uses display_name → email → short-uuid (the repo's added_by / share-tag
    fallback). An owner with no display_name surfaces its email."""
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.auth.tokens import mint_token
    from stoa.repository_auth import add_grant
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me3", email="me3@x.io", display_name="Me3", is_owner=True)
    owner_no_name = IdentityRow(subject="oidc|nn", email="nameless@x.io", display_name="")
    s.add_all([me, owner_no_name]); s.commit()
    b = Brain(name="Theirs", owner_id=owner_no_name.id)
    s.add(b); s.commit()
    add_grant(s, b.id, me.id, "read"); s.commit()
    raw, _ = mint_token(s, me.id, name="all", scope="read", brain_scope=None); s.commit()
    b_id = str(b.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}
    lst = client_db.get("/brains", headers=hdr)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    row = next(r for r in lst.json() if r["id"] == b_id)
    assert row["shared"] is True
    assert row["shared_by"]["name"] == "nameless@x.io"


# ============================================================================
# Owner-only export gate: POST /brains/{id}/export = require_brain_owner()
#
# The export route hands the caller the ENTIRE portable knowledge bundle. It was
# require_brain("read"), so ANY reader of a SHARED brain could walk off with the
# whole thing. Tighten to OWNER-ONLY (a launch-locked product decision): the gate
# layers authorize_brain("read") — existence/404 + token-scope confinement +
# fail-closed 401 — then an is_brain_owner ownership assertion (→ 403 if not owner).
#
# Gate matrix (drives the REAL token path: mint_token + Bearer, oidc mode):
#   owner (none-mode / real)         → 200
#   owner holding a READ-ONLY PAT    → 200  (min_role="read"; export is a read-shaped
#                                            copy — the tightening is on OWNERSHIP, not
#                                            token scope)
#   read-grantee (read PAT)          → 403  (NOT 404: a read-grantee already SEES the
#                                            brain — GET /brains/{id} is 200 for them —
#                                            so existence-hiding is moot; the gate denies
#                                            on ownership. 404 is reserved for zero-access
#                                            callers, per authorize_brain's own 404-vs-403
#                                            philosophy.)
#   write-grantee, non-owner         → 403  (holds write, but not ownership of the bundle)
#   cross-owner stranger (no grant)  → 404  (authorize_brain: no access → don't reveal it)
#   PAT scoped to a DIFFERENT brain  → 404  (brain_scope confinement, before any 403)
# ============================================================================
import contextlib


@contextlib.contextmanager
def _export_providers(client_db, tmp_path):
    """Install the storage + fake-LLM overrides the export route needs (best-effort bundle write),
    so a 200 path materializes and a denial path never fails for an unrelated provider reason."""
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        yield
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)


def _seed_owner_and_brain_export(client_db, *, owner_subject):
    """One owner identity + one brain it owns. Returns (owner_id, brain_id)."""
    from stoa.models import Identity as IdentityRow, Brain
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject=owner_subject, email=f"{owner_subject}@x.io", is_owner=True)
    s.add(owner); s.commit()
    b = Brain(name="research", owner_id=owner.id)
    s.add(b); s.commit()
    owner_id, bid = owner.id, str(b.id)
    s.close()
    return owner_id, bid


def _mint_for(client_db, identity_id, *, scope="write", brain_scope=None):
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, identity_id, name="tok", scope=scope, brain_scope=brain_scope); s.commit()
    s.close()
    return raw


def _grantee_and_token_export(client_db, brain_id, *, subject, role, scope):
    """A second (non-owner) identity with a `role` grant on brain_id + a PAT at `scope`.
    Returns the raw token."""
    import uuid as _uuid
    from stoa.models import Identity as IdentityRow
    from stoa.repository_auth import add_grant
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=False)
    s.add(who); s.commit()
    add_grant(s, _uuid.UUID(brain_id), who.id, role); s.commit()
    raw, _ = mint_token(s, who.id, name="tok", scope=scope, brain_scope=None); s.commit()
    s.close()
    return raw


def test_export_owner_none_mode_200(client_db, tmp_path):
    # none-mode (default): the implicit owner owns the NULL-owner brains → export is byte-identical
    # single-user (unchanged from require_brain("read")).
    with _export_providers(client_db, tmp_path):
        bid = client_db.post("/brains", json={"name": "Solo"}).json()["id"]
        r = client_db.post(f"/brains/{bid}/export")
        assert r.status_code == 200, r.text
        assert "nodes" in r.json() and "entity_pages_written" in r.json()


def test_export_true_owner_write_pat_200(client_db, tmp_path, monkeypatch):
    from stoa.api import deps
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        owner_id, bid = _seed_owner_and_brain_export(client_db, owner_subject="oidc|exp-own1")
        hdr = {"Authorization": f"Bearer {_mint_for(client_db, owner_id, scope='write')}"}
        r = client_db.post(f"/brains/{bid}/export", headers=hdr)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 200, r.text


def test_export_owner_read_only_pat_200(client_db, tmp_path, monkeypatch):
    # The read-PAT-owner case: an owner holding a READ-ONLY PAT can STILL export — export is a
    # read-shaped copy; min_role="read" so the read scope satisfies the token check, and the owner
    # passes is_brain_owner. The tightening is on IDENTITY/ownership, NOT token scope.
    from stoa.api import deps
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        owner_id, bid = _seed_owner_and_brain_export(client_db, owner_subject="oidc|exp-own2")
        hdr = {"Authorization": f"Bearer {_mint_for(client_db, owner_id, scope='read')}"}
        r = client_db.post(f"/brains/{bid}/export", headers=hdr)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 200, f"owner's read-only PAT must still export: {r.status_code} {r.text!r}"


def test_export_read_grantee_forbidden(client_db, tmp_path, monkeypatch):
    # A READ-grantee of a shared brain must NOT walk off with the whole bundle. They CAN see the
    # brain (read access), so this is 403 (ownership denial), not 404 (existence-hide).
    from stoa.api import deps
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owner_and_brain_export(client_db, owner_subject="oidc|exp-own3")
        raw = _grantee_and_token_export(client_db, bid, subject="oidc|exp-reader", role="read", scope="read")
        r = client_db.post(f"/brains/{bid}/export", headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 403, f"read-grantee exported the bundle: {r.status_code} {r.text!r}"


def test_export_write_grantee_non_owner_forbidden(client_db, tmp_path, monkeypatch):
    # A WRITE-grantee (non-owner) holds write on the brain but does NOT own it → 403. Export is an
    # owner action; a write grant is not ownership of the portable bundle.
    from stoa.api import deps
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owner_and_brain_export(client_db, owner_subject="oidc|exp-own4")
        raw = _grantee_and_token_export(client_db, bid, subject="oidc|exp-writer", role="write", scope="write")
        r = client_db.post(f"/brains/{bid}/export", headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 403, f"write-grantee exported another owner's bundle: {r.status_code} {r.text!r}"


def test_export_cross_owner_stranger_404(client_db, tmp_path, monkeypatch):
    # A DIFFERENT identity with NO grant + an unscoped write PAT → 404 (authorize_brain: no access,
    # so don't even reveal the brain exists).
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owner_and_brain_export(client_db, owner_subject="oidc|exp-own5")
        s = client_db._stoa_session_factory()
        stranger = IdentityRow(subject="oidc|exp-stranger", email="s@x.io", is_owner=False)
        s.add(stranger); s.commit(); stranger_id = stranger.id; s.close()
        hdr = {"Authorization": f"Bearer {_mint_for(client_db, stranger_id, scope='write')}"}
        r = client_db.post(f"/brains/{bid}/export", headers=hdr)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 404, f"stranger reached another owner's brain: {r.status_code} {r.text!r}"


def test_export_pat_scoped_to_other_brain_404(client_db, tmp_path, monkeypatch):
    # The owner's OWN PAT, but brain-scoped to a SIBLING brain A, POSTing export on brain B → 404
    # (brain_scope confinement fires before any ownership check — never leaks that B exists).
    from stoa.api import deps
    from stoa.models import Brain
    import uuid as _uuid
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        owner_id, a_id = _seed_owner_and_brain_export(client_db, owner_subject="oidc|exp-own6")
        s = client_db._stoa_session_factory()
        b = Brain(name="B", owner_id=owner_id); s.add(b); s.commit(); b_id = str(b.id); s.close()
        raw = _mint_for(client_db, owner_id, scope="write", brain_scope=_uuid.UUID(a_id))
        r = client_db.post(f"/brains/{b_id}/export", headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 404, f"A-scoped PAT reached sibling B's export: {r.status_code} {r.text!r}"
