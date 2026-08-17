"""C3 — group-based brain sharing (repository + resolution layer).

An owner shares a brain with an IdP/OIDC GROUP name; any caller whose current (login-fresh) group
membership includes that name gets the shared role on that brain — on every surface. ADDITIVE +
DEFAULT-OFF: with no groups and no group-grants, behavior is byte-identical to today.

EPHEMERAL FIXTURES ONLY (testcontainers pg17 via db_session). Never touches real S3 / the demo.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from stoa.auth.identity import Identity, effective_groups_max_age, fresh_groups
from stoa.config import Settings
from stoa.models import Brain, BrainGrant, BrainGroupGrant
from stoa.models import Identity as IdentityRow
from stoa.repository_auth import (
    add_group_grant,
    grant_role,
    list_group_grants,
    remove_group_grant,
    set_identity_groups,
    visible_brain_ids,
)

_NOW = datetime.now(timezone.utc)


def _seed(session, *, owner_tenant=None):
    owner = IdentityRow(subject="owner", email="o@x.io", is_owner=True, tenant_id=owner_tenant)
    session.add(owner)
    session.flush()
    brain = Brain(name="shared", owner_id=owner.id, tenant_id=owner_tenant)
    session.add(brain)
    session.flush()
    return owner, brain


# ── visible_brain_ids: union with group grants ────────────────────────────────────────────────────

def test_visible_unions_group_grant_for_matching_group(db_session):
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "partner-org", "read", None)
    db_session.flush()
    # caller carries the granted group → the brain is visible
    got = visible_brain_ids(db_session, caller.id, groups=("partner-org",), tenant_id=None)
    assert brain.id in got


def test_visible_excludes_nonmatching_group(db_session):
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "partner-org", "read", None)
    db_session.flush()
    got = visible_brain_ids(db_session, caller.id, groups=("some-other-group",), tenant_id=None)
    assert brain.id not in got


def test_visible_empty_groups_is_identical_to_today(db_session):
    """Byte-identical default-off: with groups=() the group query is skipped entirely."""
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "partner-org", "read", None)
    db_session.flush()
    # No groups on the caller → the group-granted brain is NOT visible (default-off).
    baseline = visible_brain_ids(db_session, caller.id)  # positional-only, as callers do today
    assert baseline == set()
    assert visible_brain_ids(db_session, caller.id, groups=(), tenant_id=None) == set()


# ── grant_role: group role + highest-wins ────────────────────────────────────────────────────────

def test_grant_role_returns_group_role_when_no_direct(db_session):
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "partner-org", "read", None)
    db_session.flush()
    assert grant_role(db_session, brain.id, caller.id, "read",
                      groups=("partner-org",), tenant_id=None) == "read"


def test_grant_role_write_beats_read_across_direct_and_group(db_session):
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    # direct READ grant + group WRITE grant → the highest (write) wins.
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=caller.id, role="read"))
    add_group_grant(db_session, brain.id, "partner-org", "write", None)
    db_session.flush()
    assert grant_role(db_session, brain.id, caller.id, "write",
                      groups=("partner-org",), tenant_id=None) == "write"


def test_grant_role_direct_write_beats_group_read(db_session):
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    db_session.add(BrainGrant(brain_id=brain.id, identity_id=caller.id, role="write"))
    add_group_grant(db_session, brain.id, "partner-org", "read", None)
    db_session.flush()
    assert grant_role(db_session, brain.id, caller.id, "read",
                      groups=("partner-org",), tenant_id=None) == "write"


def test_grant_role_empty_groups_inert(db_session):
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "partner-org", "write", None)
    db_session.flush()
    # No groups → no access via the group grant (byte-identical to today).
    assert grant_role(db_session, brain.id, caller.id, "read", groups=(), tenant_id=None) is None
    assert grant_role(db_session, brain.id, caller.id, "read") is None  # today's 4-arg call


# ── case-insensitivity (Federate mappers are case-insensitive) ────────────────────────────────────

def test_group_match_is_case_insensitive(db_session):
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "Partner-Org", "read", None)  # stored verbatim
    db_session.flush()
    # caller carries the lowercased form → still matches (visible + role).
    assert brain.id in visible_brain_ids(db_session, caller.id, groups=("partner-org",), tenant_id=None)
    assert grant_role(db_session, brain.id, caller.id, "read",
                      groups=("partner-org",), tenant_id=None) == "read"
    # and the stored verbatim casing is preserved
    assert list_group_grants(db_session, brain.id)[0].group_name == "Partner-Org"


# ── tenant safety ───────────────────────────────────────────────────────────────────────────────

def test_tenant_b_caller_never_matches_tenant_a_grant(db_session):
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    owner, brain = _seed(db_session, owner_tenant=tenant_a)
    caller = IdentityRow(subject="caller", email="c@x.io", tenant_id=tenant_b)
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "x", "read", tenant_a)  # tenant-A grant
    db_session.flush()
    # A caller in tenant B with group "x" must NEVER reach the tenant-A brain.
    assert visible_brain_ids(db_session, caller.id, groups=("x",), tenant_id=tenant_b) == set()
    assert grant_role(db_session, brain.id, caller.id, "read",
                      groups=("x",), tenant_id=tenant_b) is None
    # The tenant-A caller with the same group DOES reach it.
    assert brain.id in visible_brain_ids(db_session, caller.id, groups=("x",), tenant_id=tenant_a)
    assert grant_role(db_session, brain.id, caller.id, "read",
                      groups=("x",), tenant_id=tenant_a) == "read"


def test_tenant_filter_is_load_bearing_teeth(db_session):
    """Prove the tenant filter is what stops the leak: the SAME query WITHOUT the filter WOULD return
    the tenant-A brain to a tenant-B caller (a leak); the real function must NOT."""
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    owner, brain = _seed(db_session, owner_tenant=tenant_a)
    add_group_grant(db_session, brain.id, "x", "read", tenant_a)
    db_session.flush()
    # No-filter query (what a regression would produce) — WOULD leak:
    leaked = set(db_session.execute(
        select(BrainGroupGrant.brain_id).where(
            func.lower(BrainGroupGrant.group_name).in_(["x"]))).scalars())
    assert brain.id in leaked, "teeth: without the tenant filter the tenant-A brain leaks"
    # The real function, with the tenant-B caller filter, must deny:
    caller = IdentityRow(subject="caller", email="c@x.io", tenant_id=tenant_b)
    db_session.add(caller)
    db_session.flush()
    assert visible_brain_ids(db_session, caller.id, groups=("x",), tenant_id=tenant_b) == set()


def test_null_tenant_grant_matches_null_caller_only(db_session):
    """OSS single-tenant: a NULL-tenant grant matches a NULL-tenant caller; a real-tenant grant never
    matches a NULL caller and vice-versa (no `= NULL` footgun, no IS NOT DISTINCT FROM)."""
    real_tenant = uuid.uuid4()
    owner, brain = _seed(db_session)  # NULL tenant (OSS)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "x", "read", None)  # NULL-tenant grant
    db_session.flush()
    # NULL grant ↔ NULL caller: match.
    assert brain.id in visible_brain_ids(db_session, caller.id, groups=("x",), tenant_id=None)
    # NULL grant ↔ real-tenant caller: NO match.
    assert visible_brain_ids(db_session, caller.id, groups=("x",), tenant_id=real_tenant) == set()

    # real-tenant grant ↔ NULL caller: NO match.
    owner2 = IdentityRow(subject="owner2", email="o2@x.io", tenant_id=real_tenant)
    db_session.add(owner2)
    db_session.flush()
    brain2 = Brain(name="b2", owner_id=owner2.id, tenant_id=real_tenant)
    db_session.add(brain2)
    db_session.flush()
    add_group_grant(db_session, brain2.id, "x", "read", real_tenant)
    db_session.flush()
    assert brain2.id not in visible_brain_ids(db_session, caller.id, groups=("x",), tenant_id=None)


# ── freshness gate ────────────────────────────────────────────────────────────────────────────────

def test_fresh_groups_pure_helper():
    assert fresh_groups(["a", "b"], _NOW, 3600) == ("a", "b")
    assert fresh_groups(["a"], _NOW - timedelta(hours=2), 3600) == ()  # stale
    assert fresh_groups(["a"], None, 3600) == ()                        # never stamped
    assert fresh_groups([], _NOW, 3600) == ()                          # empty snapshot


def test_effective_groups_max_age_defaults_to_session_absolute():
    s = Settings()
    assert s.auth_groups_max_age_seconds is None
    assert effective_groups_max_age(s) == s.auth_session_absolute_seconds
    s2 = Settings(auth_groups_max_age_seconds=60)
    assert effective_groups_max_age(s2) == 60  # enterprise tunes it DOWN


def test_fresh_groups_boundary_is_fail_closed_at_exactly_max_age():
    """Boundary lock: a snapshot exactly at the ceiling is treated STALE (fail-closed `>=`),
    one second inside is fresh, one second beyond is stale. A group snapshot can only ever REMOVE
    access as it ages, so at the exact edge we drop rather than grant."""
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    # exactly max_age elapsed → fail-closed → ()
    assert fresh_groups(["g"], now - timedelta(seconds=3600), 3600, now=now) == ()
    # one second inside the ceiling → still fresh
    assert fresh_groups(["g"], now - timedelta(seconds=3599), 3600, now=now) == ("g",)
    # one second beyond the ceiling → stale
    assert fresh_groups(["g"], now - timedelta(seconds=3601), 3600, now=now) == ()


def test_freshness_gate_drops_stale_group_access(db_session):
    """A stamp older than the ceiling → groups treated empty → group access dropped."""
    owner, brain = _seed(db_session)
    caller = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(caller)
    db_session.flush()
    add_group_grant(db_session, brain.id, "partner-org", "read", None)
    db_session.flush()
    # simulate a stale login snapshot
    caller.groups = ["partner-org"]
    caller.groups_stamped_at = _NOW - timedelta(days=30)
    db_session.flush()
    stale = fresh_groups(caller.groups, caller.groups_stamped_at, 3600)
    assert stale == ()  # ceiling 1h, stamp 30d old → dropped
    assert visible_brain_ids(db_session, caller.id, groups=stale, tenant_id=None) == set()
    # a fresh stamp grants access
    fresh = fresh_groups(["partner-org"], _NOW, 3600)
    assert brain.id in visible_brain_ids(db_session, caller.id, groups=fresh, tenant_id=None)


# ── set_identity_groups (the single login write-point) ───────────────────────────────────────────

def test_set_identity_groups_snapshots_and_stamps(db_session):
    row = IdentityRow(subject="caller", email="c@x.io")
    db_session.add(row)
    db_session.flush()
    assert row.groups == [] and row.groups_stamped_at is None
    set_identity_groups(db_session, row.id, ["partner-org", "eng"])
    db_session.flush()
    db_session.refresh(row)
    assert row.groups == ["partner-org", "eng"]
    assert row.groups_stamped_at is not None


# ── CRUD + partial-unique dedup ──────────────────────────────────────────────────────────────────

def test_add_list_remove_group_grant(db_session):
    owner, brain = _seed(db_session)
    add_group_grant(db_session, brain.id, "partner-org", "write", None)
    db_session.flush()
    rows = list_group_grants(db_session, brain.id)
    assert [(g.group_name, g.role) for g in rows] == [("partner-org", "write")]
    remove_group_grant(db_session, brain.id, "partner-org")
    db_session.flush()
    assert list_group_grants(db_session, brain.id) == []


def test_remove_group_grant_is_tenant_scoped(db_session):
    """Defense-in-depth: remove_group_grant filters by tenant, so a delete scoped to a
    DIFFERENT tenant can never purge another tenant's grant. On OSS (NULL tenant, default arg) the
    delete is byte-identical (matches the NULL rows)."""
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    owner, brain = _seed(db_session, owner_tenant=tenant_a)
    add_group_grant(db_session, brain.id, "x", "read", tenant_a)
    db_session.flush()
    # a delete scoped to tenant B must NOT remove the tenant-A grant
    remove_group_grant(db_session, brain.id, "x", tenant_id=tenant_b)
    db_session.flush()
    assert len(list_group_grants(db_session, brain.id)) == 1  # untouched
    # the correctly-scoped delete removes it
    remove_group_grant(db_session, brain.id, "x", tenant_id=tenant_a)
    db_session.flush()
    assert list_group_grants(db_session, brain.id) == []


def test_remove_group_grant_null_tenant_default_is_byte_identical(db_session):
    """OSS path: the default (tenant_id=None) delete matches the NULL-tenant rows exactly as before."""
    owner, brain = _seed(db_session)  # NULL tenant
    add_group_grant(db_session, brain.id, "x", "read", None)
    db_session.flush()
    remove_group_grant(db_session, brain.id, "x")  # default tenant_id=None
    db_session.flush()
    assert list_group_grants(db_session, brain.id) == []


def test_add_group_grant_upsert_changes_role(db_session):
    owner, brain = _seed(db_session)
    add_group_grant(db_session, brain.id, "partner-org", "read", None)
    db_session.flush()
    add_group_grant(db_session, brain.id, "partner-org", "write", None)  # upsert same key
    db_session.flush()
    rows = list_group_grants(db_session, brain.id)
    assert len(rows) == 1 and rows[0].role == "write"


def test_partial_unique_null_tenant_blocks_dup(db_session):
    owner, brain = _seed(db_session)
    db_session.add(BrainGroupGrant(brain_id=brain.id, group_name="x", role="read", tenant_id=None))
    db_session.add(BrainGroupGrant(brain_id=brain.id, group_name="x", role="write", tenant_id=None))
    with pytest.raises(IntegrityError):
        db_session.flush()


def test_partial_unique_real_tenant_blocks_dup(db_session):
    tenant = uuid.uuid4()
    owner, brain = _seed(db_session, owner_tenant=tenant)
    db_session.add(BrainGroupGrant(brain_id=brain.id, group_name="x", role="read", tenant_id=tenant))
    db_session.add(BrainGroupGrant(brain_id=brain.id, group_name="x", role="write", tenant_id=tenant))
    with pytest.raises(IntegrityError):
        db_session.flush()


# ── Identity value object carries groups ──────────────────────────────────────────────────────────

def test_identity_vo_defaults_groups_empty():
    assert Identity(subject="s").groups == ()


def test_persisted_populates_groups_from_row(db_session):
    """_persisted (oidc/proxy web callers) reads groups from the identity row, freshness-filtered."""
    from stoa.auth.deps import _persisted
    row = IdentityRow(subject="oidc|alice", email="a@x.io")
    db_session.add(row)
    db_session.flush()
    set_identity_groups(db_session, row.id, ["partner-org"])
    db_session.flush()
    ident = _persisted(db_session, Identity(subject="oidc|alice", email="a@x.io", source="oidc"),
                       Settings())
    assert ident.groups == ("partner-org",)


def test_persisted_stale_groups_empty(db_session):
    from stoa.auth.deps import _persisted
    row = IdentityRow(subject="oidc|bob", email="b@x.io")
    db_session.add(row)
    db_session.flush()
    row.groups = ["partner-org"]
    row.groups_stamped_at = _NOW - timedelta(days=999)
    db_session.flush()
    ident = _persisted(db_session, Identity(subject="oidc|bob", email="b@x.io", source="oidc"),
                       Settings())
    assert ident.groups == ()  # stale beyond the 7-day default ceiling


def test_identity_from_bearer_populates_groups(db_session):
    """PAT + OAuth-access callers read groups from the identity row (all-surfaces)."""
    from stoa.auth.tokens import identity_from_bearer, mint_token
    row = IdentityRow(subject="tok|carol", email="c@x.io")
    db_session.add(row)
    db_session.flush()
    set_identity_groups(db_session, row.id, ["partner-org"])
    raw, _ = mint_token(db_session, row.id, name="cli")
    db_session.flush()
    # settings supplied → fresh groups populated
    ident = identity_from_bearer(db_session, raw, settings=Settings())
    assert ident is not None and ident.groups == ("partner-org",)
    # no settings → inert (fail-closed empty)
    ident2 = identity_from_bearer(db_session, raw)
    assert ident2 is not None and ident2.groups == ()


def test_oauth_access_caller_in_fresh_group_reaches_shared_brain(db_session):
    """All-surfaces reach for an OAUTH-ACCESS token (only PAT was previously covered). An
    audience-bound oauth_access token is resolvable ONLY with allow_oauth=True (the MCP surface); when
    it is, the caller's login-fresh group carries through and the group-shared brain is reachable —
    end-to-end through the MCP list surface. The default /api path (allow_oauth=False) rejects it."""
    from stoa.auth.tokens import identity_from_bearer, mint_token
    from stoa.mcp.auth import _RequestShim
    from stoa.mcp.tools import list_brains_tool
    owner, brain = _seed(db_session)
    member = IdentityRow(subject="oauth|member", email="m@x.io")
    db_session.add(member)
    db_session.flush()
    add_group_grant(db_session, brain.id, "partner-org", "read", None)
    set_identity_groups(db_session, member.id, ["partner-org"])  # fresh stamp = now()
    raw, tok = mint_token(db_session, member.id, name="oauth", scope="read")
    tok.kind = "oauth_access"  # an OAuth access token, not a hand-minted PAT
    db_session.flush()

    # allow_oauth=True (the MCP surface): the oauth_access token resolves WITH fresh groups.
    ident = identity_from_bearer(db_session, raw, allow_oauth=True, settings=Settings())
    assert ident is not None and ident.source == "token"
    assert ident.groups == ("partner-org",)
    # visible set unions the group grant …
    assert brain.id in visible_brain_ids(db_session, member.id, groups=ident.groups, tenant_id=None)
    # … and the MCP list surface (driven with the oauth bearer) returns the group-shared brain.
    req = _RequestShim(headers={"authorization": f"Bearer {raw}"})
    res = list_brains_tool(session=db_session, ident=ident, request=req)
    assert str(brain.id) in {b.id for b in res.brains}
    # the default /api bearer path (allow_oauth=False) rejects an oauth_access token.
    assert identity_from_bearer(db_session, raw, settings=Settings()) is None


# ── migration convergence (model create_all == alembic head) ─────────────────────────────────────

def test_group_grant_schema_present_after_migration(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    from stoa.models import Base
    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    insp = inspect(engine)
    assert "brain_group_grants" in set(insp.get_table_names())
    id_cols = {c["name"] for c in insp.get_columns("identities")}
    assert {"groups", "groups_stamped_at"} <= id_cols
    engine.dispose()
