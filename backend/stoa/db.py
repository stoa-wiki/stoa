import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from stoa.auth.config import RLS_GUC_NAME  # noqa: F401 — the single GUC-name home, re-exported here (RLS-later)
from stoa.config import Settings

# --- Shared on-session-open hook (the tenant-scope seam) ------------------------------------
# ONE place an external layer hooks to scope EVERY DB session to a tenant — it sets this to a
# callable that runs `SET LOCAL <RLS_GUC_NAME> = <tenant>` (via set_config(..., is_local=true))
# right as the session opens, so Postgres row-level security filters that transaction to the
# tenant's rows. The DEFAULT is None → NO-OP → single-user/self-host behavior is byte-identical
# (the OSS engine never touches it). All three session paths (session_scope, deps.get_session,
# runner.resume_job) call apply_session_open_hook at the TOP of the session lifetime, before any
# query — but INSIDE the try/with so a RAISING hook (the bad-tenant case the seam exists for) still
# runs `finally: close()` and returns the connection to the pool (else recurring bad tenants would
# leak connections and exhaust the pool). The hook MUST also tolerate an ownerless/None context
# without raising — the recovery sweep + startup open sessions before any request identity exists,
# so a hook that assumed a tenant would crash boot; a well-behaved hook returns early when there's
# no tenant. (A hook that DOES raise propagates loudly — no silent failure.)
_on_session_open: Callable[[Session], None] | None = None


def set_session_open_hook(fn: Callable[[Session], None] | None) -> None:
    """Install (or clear, with fn=None) the on-session-open hook. An external layer sets this to run the
    SET LOCAL <RLS_GUC_NAME> = <tenant> tenant-scope statement; default None keeps the engine a no-op."""
    global _on_session_open
    _on_session_open = fn


def apply_session_open_hook(session: Session) -> None:
    """Fire the on-session-open hook (if any) for a freshly-opened session. Public so all three
    session call sites use the identical seam. No-op when no hook is installed (the default).
    MUST be called INSIDE the caller's try/with so a raising hook can't leak the connection."""
    if _on_session_open is not None:
        _on_session_open(session)


# --- Tenant-parameterized scope BRACKET (1a, the NEW-1 fix) ---------------------------------
# The session-open hook above scopes the AMBIENT/request session (the tenant is known from the
# request identity before the session opens). But two paths know their tenant only AFTER reading a
# driving row: retrieval scopes PER-PARTITION, and a background job derives its tenant from the job
# row (job.brain_id → tenant). The argument-free session-open hook can't serve those — it fires
# before the row (hence the tenant) is known (NEW-1: the chicken-and-egg on the write/resume path).
# So the engine ships this SEPARATE tenant-PARAMETERIZED bracket an external layer hooks: given an
# explicit tenant_id, it runs the installed hook (which executes `SET LOCAL
# <RLS_GUC_NAME> = <tenant>` via set_config(is_local=true) after parsing tenant_id→uuid) INSIDE the
# caller's already-open transaction, then yields the session. Default hook = None = no-op =
# byte-identical (the OSS engine never touches it). Called per-partition (retrieval) AND
# per-background-job AFTER the driving row is read (fixes NEW-1). tenant_id=None (OSS: no tenant to
# derive) → no-op (nothing to scope).
_tenant_scope_hook: Callable[[Session, uuid.UUID], None] | None = None


def set_tenant_scope_hook(fn: Callable[[Session, uuid.UUID], None] | None) -> None:
    """Install (or clear, with fn=None) the tenant-scope hook. An external layer sets this to run the
    per-partition / per-background-job `SET LOCAL <RLS_GUC_NAME> = <tenant>` statement AFTER the
    driving row is read; default None keeps the engine a no-op (byte-identical self-host)."""
    global _tenant_scope_hook
    _tenant_scope_hook = fn


@contextmanager
def tenant_scope(session: Session, tenant_id: uuid.UUID | None) -> Iterator[Session]:
    """Tenant-parameterized scope BRACKET: the engine ships the bracket; an external layer's installed
    hook runs `SET LOCAL <RLS_GUC_NAME> = <tenant>` via set_config(is_local=true) after parsing
    tenant_id→uuid. Default None hook = no-op = byte-identical. Called per-partition (retrieval)
    AND per-background-job AFTER the driving row is read (fixes NEW-1). tenant_id=None (OSS: no
    tenant to derive) → no-op.

    Unlike the argument-free session-open hook (which scopes the AMBIENT session at open time), this
    takes the tenant explicitly, so it can run at the point the tenant becomes known — after the
    driving row is read — inside the caller's existing transaction."""
    if tenant_id is not None and _tenant_scope_hook is not None:
        _tenant_scope_hook(session, tenant_id)
    yield session


def make_engine(settings: Settings) -> Engine:
    return create_engine(settings.database_url, future=True)


def make_session_factory(settings: Settings) -> sessionmaker[Session]:
    return sessionmaker(bind=make_engine(settings), class_=Session, expire_on_commit=False)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """A DB session wrapped in ONE transaction: commit on success, rollback on error.

    RLS-toward: this single-transaction shape is the seam where the tenant
    guard belongs — right after the transaction opens, an external layer's on-session-open hook
    (see apply_session_open_hook) runs exactly one statement:
        session.execute(text("SELECT set_config(:g, :oid, true)"), {"g": RLS_GUC_NAME, "oid": ...})
    `set_config(..., is_local=true)` == SET LOCAL: transaction-scoped, so it can NEVER leak across a
    pooled connection (the critical pooling gotcha). The OSS default hook is None (no-op). The hook
    fires INSIDE the try so a raising hook still hits `finally: close()` (no leaked connection) while
    the exception propagates through except→raise."""
    session = factory()
    try:
        apply_session_open_hook(session)
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
