from collections.abc import Callable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from stoa.auth.identity import Identity, canonical_email
from stoa.models import Identity as IdentityRow
from stoa.repository_auth import count_owners, get_identity_by_subject


def _default_identity_row(*, subject, email, display_name, is_owner, tenant_id=None) -> IdentityRow:
    """Build a new identity row — the SINGLE construction point for both bootstrap insert sites.
    DEFAULT = today's construction: `tenant_id` stays None in the single-tenant path, so the row is
    byte-identical to the pre-seam inline `IdentityRow(...)`. The `tenant_id` column is an inert seam
    (NULL by default); an optional deployment layer can swap in its OWN factory (via
    `set_identity_row_factory`) to stamp the signing-in tenant, without forking bootstrap."""
    return IdentityRow(subject=subject, email=email, display_name=display_name,
                       is_owner=is_owner, tenant_id=tenant_id)


# Module-global factory seam. Default = `_default_identity_row` (tenant_id None →
# byte-identical). An optional deployment layer can override it at import/wire time via
# set_identity_row_factory.
_identity_row_factory = _default_identity_row


def set_identity_row_factory(fn) -> None:
    """Install the identity-row factory an optional deployment layer uses to stamp a tenant on new
    identities. The injected fn takes the same keyword args as `_default_identity_row` and returns an
    IdentityRow."""
    global _identity_row_factory
    _identity_row_factory = fn


def make_identity_row(**kwargs) -> IdentityRow:
    """Construct a new identity row through the installed factory (default = today's
    construction, tenant_id None). Both `claim_or_load_identity` insert sites go through this."""
    return _identity_row_factory(**kwargs)


def owner_allowlist(settings) -> set[str]:
    """The set of canonical (lower+strip) emails an operator has DESIGNATED as allowed to claim
    instance ownership (STOA_AUTH_OWNER_EMAILS, comma-separated). Empty config → empty set = the
    zero-config default (first VERIFIED login is owner). Tolerant of a None settings so legacy/test
    callers that don't thread settings get the empty-allowlist (zero-config) behavior."""
    raw = getattr(settings, "auth_owner_emails", "") or ""
    return {c for e in raw.split(",") if (c := canonical_email(e))}


def _email_allowed(settings, email: str) -> bool:
    """Is `email` allowed to claim ownership under the operator's allowlist? An EMPTY allowlist
    allows any email (zero-config default); a NON-empty allowlist admits ONLY its listed (canonical)
    emails. This is the allowlist half of owner-eligibility — the caller AND-s it with the login's
    verification signal (email_verified for OIDC; the proxy guard's provenance for proxy)."""
    allow = owner_allowlist(settings)
    return (not allow) or (canonical_email(email) in allow)


def _default_decide_owner(session: Session, ident: Identity) -> bool:
    """The single-tenant ownership rule: the FIRST eligible login on a fresh instance becomes THE
    one instance owner (no owner exists yet). Keys on count_owners (not count_identities) so an
    ineligible early login can't permanently brick ownership. An optional deployment layer can inject
    its OWN `decide_owner` (e.g. auto-provision a per-signup tenant owner) instead of this rule."""
    return count_owners(session) == 0


def claim_or_load_identity(session: Session, ident: Identity, *,
                           owner_eligible: bool = True,
                           decide_owner=None) -> IdentityRow:
    """Load the persisted identity for a verified caller, creating it on first sight. On first sight
    the row becomes the instance owner ONLY IF `owner_eligible` AND no owner exists yet — the
    operator designates the owner out-of-band (verified email + optional STOA_AUTH_OWNER_EMAILS
    allowlist, decided by the caller), never "whoever hits the URL first" (hardened). An
    INELIGIBLE first caller is created as a NORMAL user (is_owner=False) and the instance simply has
    NO owner until an eligible identity logs in — fail-closed (never crown the ineligible) and never
    bricked (keying on count_owners, not count_identities, lets a later eligible login still claim
    ownership after ineligible rows exist). `owner_eligible=True` default keeps existing callers/
    tests (none-mode / direct seeding) byte-identical.

    The ownership decision is injectable via `decide_owner(session, ident) -> bool` (AND-ed with
    `owner_eligible`). DEFAULT (`decide_owner=None`) uses `_default_decide_owner` = the single-tenant
    rule (no owner exists yet), byte-identical to before. An optional deployment layer can inject its
    own policy (e.g. auto-provision a per-signup tenant owner) instead of forking bootstrap.

    TOCTOU-safe: the row is inserted inside a SAVEPOINT keyed on the unique `subject`; on a
    concurrent-insert collision we re-load the winner. is_owner is decided under that guard — two
    racing first-logins cannot both become owner because a partial unique index
    (`uq_identities_single_owner`) permits at most one `is_owner=true` row — the loser's insert
    raises IntegrityError and re-loads the winner (mirrors settings_store.get_settings_row).

    Recovery handles BOTH collision types and never returns None: a same-subject collision loads
    the already-inserted row; an owner-collision (we computed first=True but lost the single-owner
    slot) re-inserts this still-legitimate identity as a NON-owner. The recovery re-insert also
    respects `owner_eligible` implicitly — it is unconditionally a NON-owner insert, so an ineligible
    caller can never be re-inserted as owner."""
    existing = get_identity_by_subject(session, ident.subject)
    if existing is not None:
        return existing
    # The ownership decision is injectable. DEFAULT (decide_owner=None) is byte-identical to today:
    # `owner_eligible and count_owners(session) == 0`. `owner_id` is the HUMAN owner of a brain
    # (single-tenant). An optional deployment layer can inject its own `decide_owner` (per-signup
    # tenant owner) AND relax the `uq_identities_single_owner` index in pooled mode via its OWN
    # migration — the default index stays as-is for single-tenant, permitting at most one is_owner=true
    # row.
    decide_owner = decide_owner or _default_decide_owner
    first = owner_eligible and decide_owner(session, ident)
    row = make_identity_row(subject=ident.subject, email=ident.email,
                            display_name=ident.display_name, is_owner=first)
    try:
        with session.begin_nested():
            session.add(row)
        return row
    except IntegrityError:
        # Two possible collisions under a concurrent first-login race:
        # (a) same-subject: another request already inserted THIS subject → load & return it.
        existing = get_identity_by_subject(session, ident.subject)
        if existing is not None:
            return existing
        # (b) owner-collision: we computed first=True but someone else won the single-owner slot
        #     (the uq_identities_single_owner partial index). We are still a legitimate new
        #     identity — re-insert as a NON-owner. This second insert cannot collide on the owner
        #     index (is_owner=False) and our subject is unique, so it succeeds.
        row = make_identity_row(subject=ident.subject, email=ident.email,
                                display_name=ident.display_name, is_owner=False)
        with session.begin_nested():
            session.add(row)
        return row


# Module-global provisioner seam. The engine exposes an INERT hook an optional deployment layer can
# install so the LIVE first-sight identity-creation path routes through that layer's per-signup
# provisioner (create account + account_members + tenant-stamped identity in ONE transaction),
# WITHOUT forking the engine. Default = None → today's claim_or_load_identity (byte-identical
# single-tenant). Distinct from set_identity_row_factory (which only builds ONE row given kwargs, with
# NO session) — this receives the session + resolved identity so a provisioner can create the sibling
# account/member rows atomically inside the identity-resolution transaction.
_identity_provisioner: "Callable[[Session, Identity], IdentityRow] | None" = None  # None => today's claim_or_load_identity


def set_identity_provisioner(fn: "Callable[[Session, Identity], IdentityRow] | None") -> None:
    """Install a per-signup provisioner: create account + account_members + tenant-stamped
    identity in ONE transaction, returning the IdentityRow. Default None keeps single-tenant
    claim_or_load_identity (byte-identical single-user).

    SECURITY CONTRACT (see provision_identity): an installed provisioner receives ONLY (session, ident)
    — the caller-computed `owner_eligible` gate is NOT forwarded and is deliberately the provisioner's
    responsibility to re-enforce."""
    global _identity_provisioner
    _identity_provisioner = fn


def provision_identity(*, session, ident, owner_eligible: bool = True) -> "IdentityRow":
    """The single first-sight identity-creation entrypoint the live auth paths call. An installed
    provisioner wins (e.g. account+member+tenant-stamped identity in one txn); else today's
    claim_or_load_identity(owner_eligible=...) — byte-identical single-user.

    SECURITY CONTRACT: an installed provisioner receives ONLY (session, ident) — the caller-computed
    `owner_eligible` (owner allowlist ∧ email-verification gate) is NOT forwarded and is deliberately
    the provisioner's responsibility to re-enforce. A future provisioner author must NOT assume
    eligibility flows through here (that would reintroduce the owner-bootstrap gap). A multi-tenant
    provisioner must apply its own eligibility gating AND create tenant identities with is_owner=FALSE —
    instance-ownership must never be granted per-signup."""
    p = _identity_provisioner
    if p is not None:
        return p(session, ident)
    return claim_or_load_identity(session, ident, owner_eligible=owner_eligible)
