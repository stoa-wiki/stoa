"""The read-only-write security bug.

Today /ask authorizes READ/visibility only (chat._brain_ids → visible_brain_ids), but when the
request sets file_back=true it WRITES a Page + Event into brain_ids[0] (pipeline.record_answer). So a
READ-only grantee — someone granted only read access to a brain on a team self-host — can write an
"answer" page into a brain they cannot write to. These tests pin the fix: file_back must be gated
behind WRITE authorization, on BOTH the blocking /ask and its streaming twin, while a plain read
(file_back=false) and a legitimate OWNER file-back are unaffected.
"""

import pytest
from stoa.api import deps
from stoa.auth.deps import current_identity
from stoa.auth.identity import Identity
from stoa.models import Identity as IdentityRow, Brain, Page
from stoa.providers.llm import FakeLLM
from stoa.repository_auth import add_grant


@pytest.fixture()
def owner_and_readonly_grantee(client_db, monkeypatch):
    """Seed owner A + a brain owned by A, and a second identity B with a READ (not write) grant on
    that brain. Auth is on (oidc). Yields the ids; the caller flips current_identity to A or B.

    Both identity rows are persisted so authorize_brain/_brain_ids resolve a real owner_id for each
    (current_identity normally persists the caller; the dependency_override below bypasses that, so
    we seed the rows here to match reality — matching test_auth_source_job_authz.py)."""
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|owner", email="owner@x.io", is_owner=True); s.add(owner); s.commit()
    grantee = IdentityRow(subject="oidc|grantee", email="grantee@x.io"); s.add(grantee); s.commit()
    brain = Brain(name="shared", owner_id=owner.id); s.add(brain); s.commit()
    add_grant(s, brain.id, grantee.id, "read"); s.commit()   # READ grant only — not write
    ids = {"brain_id": str(brain.id), "brain_uuid": brain.id}; s.close()
    yield ids
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def _as(client_db, subject, email):
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject=subject, email=email, source="oidc")


def _answer_pages(client_db, brain_uuid):
    s = client_db._stoa_session_factory()
    n = s.query(Page).filter_by(brain_id=brain_uuid, kind="answer").count()
    s.close()
    return n


def test_readonly_grantee_cannot_file_back_via_ask(client_db, owner_and_readonly_grantee):
    """The bug: read-only grantee B posts /ask with file_back=true. It must be REJECTED (403) and,
    independently, NO answer page may be written to the brain B only has read access to."""
    ids = owner_and_readonly_grantee
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["An answer."])
    _as(client_db, "oidc|grantee", "grantee@x.io")

    r = client_db.post(f"/brains/{ids['brain_id']}/ask",
                       json={"question": "anything?", "file_back": True})

    assert r.status_code == 403, f"read-only grantee file_back must be 403, got {r.status_code}"
    # The load-bearing assertion: no answer page was written to a brain B can't write to.
    assert _answer_pages(client_db, ids["brain_uuid"]) == 0, "no answer page may be filed by a read-only grantee"


def test_readonly_grantee_cannot_file_back_via_ask_stream(client_db, owner_and_readonly_grantee):
    """Same gate on the streaming twin: the file_back write lives here too (record_answer in the
    generator's finally). A read-only grantee's file_back stream must be rejected before any write —
    and the /ask/stream must never file an answer page for them."""
    ids = owner_and_readonly_grantee
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["An answer."])
    _as(client_db, "oidc|grantee", "grantee@x.io")

    with client_db.stream("POST", f"/brains/{ids['brain_id']}/ask/stream",
                          json={"question": "anything?", "file_back": True}) as r:
        status = r.status_code
        if status == 200:
            "".join(r.iter_text())   # drain to run the generator's finally (the write path)

    assert status == 403, f"read-only grantee file_back stream must be 403, got {status}"
    assert _answer_pages(client_db, ids["brain_uuid"]) == 0, "no answer page may be filed by a read-only grantee (stream)"


def test_readonly_grantee_can_still_read_via_ask(client_db, owner_and_readonly_grantee):
    """The fix must not touch a plain read: file_back=false for the read-only grantee stays 200."""
    ids = owner_and_readonly_grantee
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["An answer."])
    _as(client_db, "oidc|grantee", "grantee@x.io")

    r = client_db.post(f"/brains/{ids['brain_id']}/ask",
                       json={"question": "anything?", "file_back": False})

    assert r.status_code == 200, f"read (file_back=false) must still work for the grantee, got {r.status_code}"
    assert _answer_pages(client_db, ids["brain_uuid"]) == 0, "a plain read must not file any page"


def test_owner_can_still_file_back_via_ask(client_db, owner_and_readonly_grantee):
    """The fix must not break legitimate owner file-back: owner A posts file_back=true → 200 and a
    page IS written."""
    ids = owner_and_readonly_grantee
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=["An answer."])
    _as(client_db, "oidc|owner", "owner@x.io")

    r = client_db.post(f"/brains/{ids['brain_id']}/ask",
                       json={"question": "anything?", "file_back": True})

    assert r.status_code == 200, f"owner file_back must still work, got {r.status_code}"
    assert _answer_pages(client_db, ids["brain_uuid"]) == 1, "owner file_back must file exactly one answer page"
