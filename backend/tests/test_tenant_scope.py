"""1a: a tenant-parameterized scope BRACKET the overlay uses to SET the GUC per-partition and
per-background-job. Default (no overlay hook) = no-op → byte-identical. The engine ships the
bracket; the actual SET LOCAL app.current_tenant is the overlay's installed hook."""
import uuid
from stoa import db


def test_tenant_scope_default_is_noop_and_yields_session(db_session):
    tid = uuid.uuid4()
    with db.tenant_scope(db_session, tid) as s:
        assert s is db_session          # yields the same session
    # No hook installed → nothing set; no error.


def test_tenant_scope_invokes_installed_hook(db_session):
    seen = []
    db.set_tenant_scope_hook(lambda session, tenant_id: seen.append((session, tenant_id)))
    try:
        tid = uuid.uuid4()
        with db.tenant_scope(db_session, tid):
            pass
        assert seen == [(db_session, tid)]
    finally:
        db.set_tenant_scope_hook(None)


def test_tenant_scope_none_tenant_is_noop(db_session):
    # OSS resume path passes tenant_id=None (no tenant to derive) → hook NOT called, no-op.
    called = []
    db.set_tenant_scope_hook(lambda s, t: called.append(t))
    try:
        with db.tenant_scope(db_session, None) as s:
            assert s is db_session
        assert called == []            # None tenant → hook skipped (nothing to scope)
    finally:
        db.set_tenant_scope_hook(None)


def test_tenant_scope_default_hook_is_none():
    assert db._tenant_scope_hook is None
