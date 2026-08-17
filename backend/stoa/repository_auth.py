import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from stoa.auth.roles import ROLE_RANK
from stoa.models import Brain, BrainGrant, BrainGroupGrant
from stoa.models import Identity as IdentityRow


def _tenant_match(caller_tenant: uuid.UUID | None):
    """A SQL predicate confining a group-grant row to the caller's tenant (the LOAD-BEARING
    tenant-confinement filter). Branch EXPLICITLY on None: `tenant_id IS NULL` for a NULL (OSS single-tenant) caller,
    else `tenant_id = :caller_tenant`. NEVER `= NULL` (always UNKNOWN) and deliberately NOT
    `IS NOT DISTINCT FROM` (a red-team-flagged NULL footgun that would let a NULL caller match every
    NULL grant across tenants) — so a caller in tenant B can never match a tenant-A grant."""
    if caller_tenant is None:
        return BrainGroupGrant.tenant_id.is_(None)
    return BrainGroupGrant.tenant_id == caller_tenant


def _higher_role(a: str | None, b: str | None) -> str | None:
    """The higher-capability of two roles by ROLE_RANK ('write' beats 'read'); None is "no role"."""
    if a is None:
        return b
    if b is None:
        return a
    return a if ROLE_RANK.get(a, -1) >= ROLE_RANK.get(b, -1) else b


def _group_granted_brain_ids(session: Session, groups, tenant_id: uuid.UUID | None) -> set[uuid.UUID]:
    """Brain ids granted to ANY of `groups` (case-insensitive) within the caller's tenant. Caller must
    ensure `groups` is non-empty (an empty `groups` never reaches here — the group query is skipped)."""
    lowered = [g.lower() for g in groups]
    rows = session.execute(
        select(BrainGroupGrant.brain_id).where(
            func.lower(BrainGroupGrant.group_name).in_(lowered),
            _tenant_match(tenant_id))).scalars()
    return set(rows)


def _best_group_role(session: Session, brain_id: uuid.UUID, groups,
                     tenant_id: uuid.UUID | None) -> str | None:
    """The highest group-grant role on THIS brain across the caller's (case-insensitive) groups within
    their tenant, or None. Caller ensures `groups` is non-empty."""
    lowered = [g.lower() for g in groups]
    roles = session.execute(
        select(BrainGroupGrant.role).where(
            BrainGroupGrant.brain_id == brain_id,
            func.lower(BrainGroupGrant.group_name).in_(lowered),
            _tenant_match(tenant_id))).scalars()
    best: str | None = None
    for r in roles:
        best = _higher_role(best, r)
    return best


def get_identity_by_subject(session: Session, subject: str) -> IdentityRow | None:
    return session.execute(
        select(IdentityRow).where(IdentityRow.subject == subject)).scalars().first()


def get_identity_by_email(session: Session, email: str) -> IdentityRow | None:
    """First identity with this email (the human-facing invite key). Email is not unique in the
    schema, so this returns the earliest-created match; good enough for v1 self-host sharing."""
    return session.execute(
        select(IdentityRow).where(IdentityRow.email == email)
        .order_by(IdentityRow.created_at)).scalars().first()


def count_identities(session: Session) -> int:
    return session.execute(select(func.count()).select_from(IdentityRow)).scalar_one()


def count_owners(session: Session) -> int:
    """How many instance owners exist (0 or 1 — the uq_identities_single_owner partial index caps it
    at one). The owner-bootstrap decision keys on THIS, not count_identities: an owner is crowned iff
    NO owner exists yet, so an ineligible early login (unverified / not on the owner allowlist) is
    created as a normal user WITHOUT permanently blocking a later eligible login from claiming
    ownership (keying on count_identities==0 would brick the instance the moment any row exists)."""
    return session.execute(
        select(func.count()).select_from(IdentityRow).where(IdentityRow.is_owner.is_(True))
    ).scalar_one()


def visible_brain_ids(session: Session, owner_id: uuid.UUID | None, *,
                      groups=(), tenant_id: uuid.UUID | None = None) -> set[uuid.UUID]:
    """The set of brain ids the identity may read: brains it owns UNION brains granted directly to it
    UNION brains group-granted to any of the caller's (login-fresh) `groups`. When owner_id is None
    (implicit owner / no-auth), the visible set is the NULL-owner brains (today's local brains). This
    is the one function every scoped read funnels through.

    `groups` (C3) is the caller's already-freshness-filtered group membership; `tenant_id` is the
    caller's home tenant (the tenant filter). When `groups` is EMPTY the group query is SKIPPED entirely,
    so with no groups configured / no group-grants the result is BYTE-IDENTICAL to today."""
    if owner_id is None:
        rows = session.execute(select(Brain.id).where(Brain.owner_id.is_(None))).scalars()
        return set(rows)
    owned = session.execute(select(Brain.id).where(Brain.owner_id == owner_id)).scalars()
    granted = session.execute(
        select(BrainGrant.brain_id).where(BrainGrant.identity_id == owner_id)).scalars()
    result = set(owned) | set(granted)
    if groups:
        result |= _group_granted_brain_ids(session, groups, tenant_id)
    return result


def grant_role(session: Session, brain_id: uuid.UUID, owner_id: uuid.UUID | None,
               role: str, *, groups=(), tenant_id: uuid.UUID | None = None) -> str | None:
    """The caller's effective role on a brain: 'write' if owner, else the HIGHEST of the direct-grant
    role and the group-grant role ('write' beats 'read'), else None.

    `groups` (C3) is the caller's already-freshness-filtered group membership; `tenant_id` is the
    caller's home tenant (the tenant filter). When `groups` is EMPTY the group lookup is SKIPPED, so the
    result is BYTE-IDENTICAL to today (owner → 'write'; else the direct-grant role or None)."""
    brain = session.get(Brain, brain_id)
    if brain is None:
        return None
    if owner_id is not None and brain.owner_id == owner_id:
        return "write"
    if owner_id is None and brain.owner_id is None:
        return "write"  # implicit owner owns the NULL-owner brains
    g = session.execute(select(BrainGrant).where(BrainGrant.brain_id == brain_id)
                        .where(BrainGrant.identity_id == owner_id)).scalars().first()
    direct = g.role if g else None
    group_role = _best_group_role(session, brain_id, groups, tenant_id) if groups else None
    return _higher_role(direct, group_role)


def set_identity_groups(session: Session, identity_id: uuid.UUID, groups) -> None:
    """Snapshot the caller's normalized group list onto their identity row + stamp groups_stamped_at =
    now(). Written ONLY on a fresh INTERACTIVE OIDC login (the callback), and only when that connection
    configures a groups claim (opt-in) — the SINGLE write-point for groups. Other surfaces (PATs,
    OAuth clients) do NOT re-stamp: they READ this row-stored snapshot per request (freshness-gated at
    resolution), so between logins every surface sees the same bounded groups. A missing row is a no-op
    (defensive; the callback always resolves a row first)."""
    row = session.get(IdentityRow, identity_id)
    if row is None:
        return
    row.groups = list(groups or [])
    row.groups_stamped_at = datetime.now(timezone.utc)


def caller_tenant_id(session: Session, ident) -> uuid.UUID | None:
    """The caller's home tenant, read from their persisted identity row — the tenant filter every
    group-grant lookup is scoped by. None in none-mode, when the row can't be resolved, or on OSS
    single-tenant (identities.tenant_id is inert/NULL there → byte-identical).

    Retained as a public helper for external/managed tenant-derivation consumers. The OSS list surfaces
    (list_all / MCP list / resolve_brain) no longer call it — they resolve the caller row ONCE and read
    `row.tenant_id` inline (avoiding a redundant second identity SELECT); this stays as the single named
    tenant-derivation for any caller that has an `ident` but not the already-loaded row."""
    if getattr(ident, "source", None) == "none":
        return None
    row = get_identity_by_subject(session, ident.subject)
    return row.tenant_id if row is not None else None


def add_group_grant(session: Session, brain_id: uuid.UUID, group_name: str, role: str,
                    tenant_id: uuid.UUID | None) -> BrainGroupGrant:
    """Upsert a (brain, group_name) group-grant to `role`, stamping `tenant_id` EXPLICITLY (the managed
    before_flush stamper skips Tier-2 tables) from the brain owner's home tenant (NULL on OSS). The
    upsert dedup key matches the partial unique indexes exactly: (brain_id, group_name) within the
    caller's tenant. group_name is stored VERBATIM (auth matching lowercases both sides)."""
    existing = session.execute(
        select(BrainGroupGrant).where(
            BrainGroupGrant.brain_id == brain_id,
            BrainGroupGrant.group_name == group_name,
            _tenant_match(tenant_id))).scalars().first()
    if existing is not None:
        existing.role = role
        return existing
    g = BrainGroupGrant(brain_id=brain_id, group_name=group_name, role=role, tenant_id=tenant_id)
    session.add(g)
    return g


def remove_group_grant(session: Session, brain_id: uuid.UUID, group_name: str,
                       tenant_id: uuid.UUID | None = None) -> None:
    """Delete the (brain, group_name) group-grant, constrained to `tenant_id` via the SAME explicit-None
    `_tenant_match` tenant filter every group-grant lookup uses.

    Defense-in-depth: a brain's group-grants all share ONE tenant (its owner's), so the tenant filter is
    redundant for correctness TODAY — but adding it means a DELETE can never reach across the tenant wall
    even if a future managed data shape ever colocated (brain, group_name) rows under different tenants
    (or a caller passed a mismatched tenant). Behavior is byte-identical on OSS: the default
    `tenant_id=None` → `tenant_id IS NULL`, matching the NULL-tenant rows exactly as before."""
    session.execute(delete(BrainGroupGrant).where(
        BrainGroupGrant.brain_id == brain_id,
        BrainGroupGrant.group_name == group_name,
        _tenant_match(tenant_id)))


def list_group_grants(session: Session, brain_id: uuid.UUID) -> list[BrainGroupGrant]:
    return list(session.execute(
        select(BrainGroupGrant).where(BrainGroupGrant.brain_id == brain_id)
        .order_by(BrainGroupGrant.created_at)).scalars())


def add_grant(session: Session, brain_id: uuid.UUID, identity_id: uuid.UUID, role: str) -> BrainGrant:
    """Upsert a (brain, identity) grant to `role`."""
    g = session.execute(select(BrainGrant).where(BrainGrant.brain_id == brain_id)
                        .where(BrainGrant.identity_id == identity_id)).scalars().first()
    if g is not None:
        g.role = role
        return g
    g = BrainGrant(brain_id=brain_id, identity_id=identity_id, role=role)
    session.add(g)
    return g


def remove_grant(session: Session, brain_id: uuid.UUID, identity_id: uuid.UUID) -> None:
    from sqlalchemy import delete
    session.execute(delete(BrainGrant).where(BrainGrant.brain_id == brain_id)
                    .where(BrainGrant.identity_id == identity_id))


def list_grants(session: Session, brain_id: uuid.UUID) -> list[BrainGrant]:
    return list(session.execute(
        select(BrainGrant).where(BrainGrant.brain_id == brain_id)
        .order_by(BrainGrant.created_at)).scalars())
