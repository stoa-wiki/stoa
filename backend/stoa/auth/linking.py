"""Account-linking: resolve an OIDC login to a persisted identity, linking multiple providers for
the SAME human, and merging a pending invite's shared-brain grants on first real login.

THE SECURITY-CRITICAL RULE (account-takeover guard): a login LINKS to an existing identity only via
(a) an exact, previously-recorded (provider, subject) login — the IdP's stable cryptographic
assertion — or (b) a VERIFIED email that matches an existing (non-invite) identity. An UNVERIFIED
email NEVER links and NEVER merges an invite: otherwise anyone who can present an id_token asserting
`email=victim@x` with `email_verified=false` (e.g. a self-registered account on a permissive IdP)
would seize the victim's identity and every brain shared with it. Verification is the IdP's promise
that the human controls that mailbox; without it, email is just an attacker-chosen string.

Resolution order (first match wins):
  1. Known (provider, subject) login → its identity. Idempotent; the unique constraint on
     (provider, subject) means at most one identity per exact login.
  1b/1c. Legacy fallback (rows that predate identity_logins) — see resolve_or_link. Safe because it
     is namespaced by provider (1b) or gated to the single legacy provider (1c).
  2. VERIFIED email matches an existing non-invite identity (with a non-empty email) → LINK.
  3. Otherwise a fresh identity (first-ever becomes the instance owner, via claim_or_load_identity).
     A fresh identity created for an UNVERIFIED login stores email="" — never the attacker-chosen
     email — so it can never become a linking key (blocks account PRE-HIJACKING; see Fix A/B below).
On a verified-email resolution we also merge any pending `invite|<email>` identity's grants into the
resolved identity (the shared-brain handoff), then delete the spent invite.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from stoa.auth import bootstrap  # module import: the managed gate reads bootstrap._identity_provisioner LIVE
from stoa.auth.bootstrap import _email_allowed, provision_identity
from stoa.auth.identity import Identity
from stoa.models import BrainGrant, Identity as IdentityRow, IdentityLogin
from stoa.repository_auth import count_owners, get_identity_by_subject


def resolve_or_link(session: Session, *, provider: str, subject: str, email: str,
                    email_verified: bool, display_name: str, trust_email: bool = False,
                    settings=None) -> IdentityRow:
    """Resolve an OIDC login to a persisted identity (see module docstring for the security rule).

    `settings` carries the owner-bootstrap policy (STOA_AUTH_OWNER_EMAILS). It is optional so
    existing/test callers default to the zero-config behavior (empty allowlist → owner-eligibility
    is just email_verified).

    `trust_email` marks the ASSERTING login's connection as a trust-email connection (its
    email_verified is operator-coerced). When True it SKIPS the step-2 verified-email cross-link
    (see step 2) so a trust-email connection can never seize an identity a DIFFERENT provider
    verified. Default False (backward-compatible) → step 2 unchanged for existing/test callers."""
    # 1. Exact known login — the stable, provider-asserted key. Idempotent.
    existing_login = session.execute(
        select(IdentityLogin).where(IdentityLogin.provider == provider,
                                    IdentityLogin.subject == subject)).scalars().first()
    if existing_login is not None:
        row = session.get(IdentityRow, existing_login.identity_id)
        if row is not None:
            if email_verified and email:
                # Same-person email upgrade: if this identity's linking email was never established
                # (empty — e.g. it was first created by an UNVERIFIED login, which Fix A stores as
                # email="") and THIS login is verified, promote the now-verified email to the
                # identity's label/linking key. Safe: step 1 already proved this is the SAME human
                # (exact provider+subject), so we're upgrading their OWN row, never linking two people.
                if not row.email:
                    row.email = email
                # Owner-claim recovery (symmetric with the invite-merge below): if the operator's
                # FIRST login was UNVERIFIED (Fix A left this row is_owner=False, email="") and THIS
                # verified relogin is owner-eligible, claim the still-empty owner slot here too.
                # WITHOUT this, the designated operator who self-relogs (unverified → verified on the
                # SAME provider+subject) stays a non-owner forever — a later different-provider login
                # links into this owner-less row and the instance can never gain an owner (fail-closed
                # but bricked). Safe: step 1 already proved this is the SAME human, so flipping is_owner
                # on their OWN row never links two people; email_verified is True in this branch;
                # count_owners()==0 guarantees we never create a second owner (defense-in-depth on the
                # uq_identities_single_owner partial index). Only ever False→True. `settings` may be
                # None (legacy callers) → _email_allowed(None, ...) is True, i.e. zero-config eligible.
                if (_email_allowed(settings, email) and not row.is_owner
                        and count_owners(session) == 0):
                    row.is_owner = True
                # Also merge any pending invite for this now-verified email. WITHOUT this, an
                # unverified-first → verified-relogin sequence would strand the invited grant
                # FOREVER: the first (unverified) login skips the merge, and every later login
                # early-returns here before the step-3 merge can run — so Sam would silently never
                # see the brain shared with them. _merge_invite no-ops when there is no invite (or it
                # is already this identity), so this is safe + idempotent. Guarded by email_verified
                # so an unverified relogin NEVER merges (the pre-hijack guard holds).
                _merge_invite(session, email=email, into=row)
            return row
        # A login whose identity was deleted out from under it (should not happen — ON DELETE
        # CASCADE removes the login too). Fall through and re-resolve rather than return None.

    target: IdentityRow | None = None

    # 1b. Legacy identity created by a prior resolve_or_link run WITHOUT a login row (composite
    #     subject). Namespaced by provider, so unambiguous.
    target = get_identity_by_subject(session, f"{provider}|{subject}")

    # 1c. Legacy identity created by the pre-multi-provider callback, which keyed on the RAW subject.
    #     ONLY for the single legacy provider slug (stoa_idp): a raw `sub` uniquely identifies that
    #     pre-multi-provider user. Doing a raw-subject lookup for ANY other provider would be unsafe —
    #     `sub` is unique only WITHIN a provider, so two providers could collide onto one human.
    if target is None and provider == "stoa_idp":
        target = get_identity_by_subject(session, subject)

    # 2. Verified-email link to an existing NON-invite identity. Unverified email never reaches here
    #    (the takeover guard). Deterministic (earliest-created) if somehow more than one shares it.
    #    Fix B (pre-hijack defense): `email != ""` is belt-and-suspenders — an unverified pre-seed has
    #    identities.email="" (Fix A below), so an empty-email row can never be matched even if a future
    #    bug left `email` empty here. Combined with `notlike("invite|%")`, step 2 only ever links to an
    #    identity whose email was ESTABLISHED by a verified login.
    #
    #    TWO fail-closed gates SKIP step 2 (falling through to a fresh identity, step 3 — never seizing
    #    another identity). Both default INERT, so the deployed OSS single-tenant / single-provider /
    #    no-trust-email path is byte-identical to before:
    #      (a) MANAGED gate: an identity provisioner is installed (bootstrap._identity_provisioner). A
    #          managed/pooled deployment provisions a per-signup tenant, so there is NO legitimate
    #          cross-subject email link — step 2 runs BEFORE the per-subject provisioner and has no
    #          tenant filter, so without this gate a new signup asserting an EXISTING tenant's email
    #          would link into that tenant (cross-tenant breach, red-team Attack 3). Read live off the
    #          module so a runtime set_identity_provisioner is honored. OSS installs no provisioner → inert.
    #      (b) TRUST-EMAIL gate: the ASSERTING login's connection is a trust-email connection
    #          (`trust_email`). A trust-email connection's email_verified is operator-coerced, so it may
    #          vouch for its OWN namespace's subjects — but it must NEVER auto-link (cross-provider) into
    #          an identity a DIFFERENT provider verified (red-team Attack 1). A genuinely-verified
    #          NON-trust-email provider keeps today's step-2 behavior (the accepted multi-provider
    #          same-person link the operator opted into). Default trust_email=False → inert.
    _step2_gated = trust_email or bootstrap._identity_provisioner is not None
    if target is None and email_verified and email and not _step2_gated:
        target = session.execute(
            select(IdentityRow)
            .where(IdentityRow.email == email, IdentityRow.email != "",
                   IdentityRow.subject.notlike("invite|%"))
            .order_by(IdentityRow.created_at)).scalars().first()

    # 3. Fresh identity (first-ever becomes the instance owner, TOCTOU-safe in claim_or_load_identity).
    #    Fix A (pre-hijack defense — account PRE-HIJACKING / Sudhodanan & Paverd 2022): an UNVERIFIED
    #    login must NOT persist its (attacker-chosen) email as this identity's linking key, or an
    #    attacker who logs in FIRST with the victim's email pre-seeds a row that the victim's LATER
    #    verified login then matches on (step 2) and links INTO — capturing the victim (and on a fresh
    #    instance, the OWNER identity). So store email="" for an unverified login; only a VERIFIED login
    #    establishes identities.email. The IdentityLogin row below still keeps the raw asserted email for
    #    provenance (it is NOT a linking key — only identities.email is).
    if target is None:
        # Owner-bootstrap: this fresh identity may claim instance ownership ONLY IF the login's email
        # is VERIFIED (closes the verification-agnostic gap — an unverified first login must never be
        # crowned) AND it clears the operator's owner allowlist (empty allowlist → any verified email;
        # non-empty → only a designated email). claim_or_load_identity still requires no owner to exist
        # yet, so an ineligible early login is created as a normal user and ownership waits for the
        # designated operator.
        owner_eligible = email_verified and _email_allowed(settings, email)
        target = provision_identity(session=session, ident=Identity(
            subject=f"{provider}|{subject}", email=(email if email_verified else ""),
            display_name=display_name, source="oidc"), owner_eligible=owner_eligible)

    # Record this login (idempotent-forward: legacy rows get a login row on next login so step 1 hits
    # thereafter). Guarded against the (provider, subject) unique constraint so a concurrent race
    # can't crash the callback — it adopts the winner's identity instead.
    target = _attach_login(session, target, provider=provider, subject=subject, email=email)

    # Merge a pending invite ONLY on a verified-email resolution (never on an unverified login — that
    # would hand the victim's shared brains to the attacker).
    if email_verified and email:
        _merge_invite(session, email=email, into=target)
    return target


def _attach_login(session: Session, target: IdentityRow, *, provider: str, subject: str,
                  email: str) -> IdentityRow:
    """Insert the (provider, subject) login row for `target`, inside a SAVEPOINT so a unique-
    constraint collision (concurrent same-login race) doesn't poison the outer transaction. On
    collision, adopt the winner's identity (prefer the already-linked identity)."""
    try:
        with session.begin_nested():
            session.add(IdentityLogin(identity_id=target.id, provider=provider,
                                      subject=subject, email=email))
        return target
    except IntegrityError:
        login = session.execute(
            select(IdentityLogin).where(IdentityLogin.provider == provider,
                                        IdentityLogin.subject == subject)).scalars().first()
        if login is not None:
            existing = session.get(IdentityRow, login.identity_id)
            if existing is not None:
                return existing
        return target


def _merge_invite(session: Session, *, email: str, into: IdentityRow) -> None:
    """Fold a pending `invite|<email>` identity's brain grants into `into`, then delete the spent
    invite. Idempotent + collision-safe: if `into` already holds a grant on a brain the invite also
    granted (uq_grant_brain_identity would collide), keep the stronger role and drop the duplicate,
    so the merge never crashes on a double-grant."""
    invite = session.execute(
        select(IdentityRow).where(IdentityRow.subject == f"invite|{email}")).scalars().first()
    if invite is None or invite.id == into.id:
        return
    invite_grants = session.execute(
        select(BrainGrant).where(BrainGrant.identity_id == invite.id)).scalars().all()
    for g in invite_grants:
        existing = session.execute(
            select(BrainGrant).where(BrainGrant.brain_id == g.brain_id,
                                     BrainGrant.identity_id == into.id)).scalars().first()
        if existing is None:
            g.identity_id = into.id
        else:
            if g.role == "write" and existing.role != "write":
                existing.role = "write"   # keep the higher privilege
            session.delete(g)
    # Land the reassignments before deleting the invite, so the ON DELETE CASCADE on the invite row
    # can't sweep away a grant we just moved to `into`.
    session.flush()
    session.delete(invite)
