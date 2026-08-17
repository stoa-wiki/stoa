import pytest
from stoa.api import deps
from stoa.auth.deps import current_identity
from stoa.auth.identity import Identity


@pytest.fixture()
def foreign_source_and_job(client_db, monkeypatch):
    """A source + an ingest-job owned by ANOTHER identity's brain; caller has no access."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    from stoa.models import Identity as IdentityRow, Brain, Source, IngestJob
    s = client_db._stoa_session_factory()
    other = IdentityRow(subject="oidc|other", email="o@x.io", is_owner=True); s.add(other); s.commit()
    # The caller (oidc|me) is a REAL logged-in user who simply lacks access — persist their identity
    # row so authorize_brain resolves a real owner_id (current_identity always persists the caller;
    # the override below bypasses that, so we seed the row here to match reality). Without a row the
    # fail-closed guard 401s (unresolvable identity) instead of the 404-no-access we assert on.
    me = IdentityRow(subject="oidc|me", email="me@x.io"); s.add(me); s.commit()
    brain = Brain(name="theirs", owner_id=other.id); s.add(brain); s.commit()
    src = Source(brain_id=brain.id, title="secret.pdf", context_note="", storage_uri="s3://x",
                 status="review", staged_plan={"nodes": [], "claims": [], "edges": []})
    s.add(src); s.commit()
    job = IngestJob(brain_id=brain.id, kind="analyze", status="error"); s.add(job); s.commit()
    ids = {"source_id": str(src.id), "job_id": str(job.id)}; s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    yield ids
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_foreign_source_routes_404(client_db, foreign_source_and_job):
    sid = foreign_source_and_job["source_id"]
    assert client_db.get(f"/sources/{sid}/review").status_code == 404
    assert client_db.post(f"/sources/{sid}/commit", json={}).status_code == 404
    assert client_db.post(f"/sources/{sid}/reanalyze", json={"instructions": "x"}).status_code == 404
    assert client_db.post(f"/sources/{sid}/discard").status_code == 404


def test_foreign_job_routes_404(client_db, foreign_source_and_job):
    jid = foreign_source_and_job["job_id"]
    assert client_db.get(f"/ingest-jobs/{jid}").status_code == 404
    assert client_db.post(f"/ingest-jobs/{jid}/retry").status_code == 404


def test_owner_still_reaches_own_source_and_job(client_db, monkeypatch):
    # Sanity: the OWNER of the brain still gets through (not a blanket 404). Uses none-mode-off →
    # owner identity that matches the brain owner.
    from stoa.models import Identity as IdentityRow, Brain, Source, IngestJob
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit()
    brain = Brain(name="mine", owner_id=me.id); s.add(brain); s.commit()
    job = IngestJob(brain_id=brain.id, kind="analyze", status="error"); s.add(job); s.commit()
    jid = str(job.id); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    # GET the job → 200 (owner can read it), NOT 404
    assert client_db.get(f"/ingest-jobs/{jid}").status_code == 200
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
