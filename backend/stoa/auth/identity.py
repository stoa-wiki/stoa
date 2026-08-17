from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

IMPLICIT_OWNER_SUBJECT = "stoa:implicit-owner"  # the single 'operator' identity in none-mode


@dataclass(frozen=True)
class Identity:
    """A resolved caller. `subject` is the stable key (IdP `sub`, or the implicit-owner sentinel);
    `email` is the human label. `source` records how it was resolved (for the transparency note).

    `groups` is the caller's ALREADY-FRESHNESS-FILTERED IdP/OIDC group membership (C3 group sharing):
    the login snapshot on the identity row, dropped to () when stale (see fresh_groups). It is computed
    ONCE at identity resolution (_persisted / identity_from_bearer) so the access layer
    (grant_role / visible_brain_ids) never does time math — it just receives fresh groups (empty in
    none-mode and whenever no group claim is configured, keeping the default-off path byte-identical).
    A tuple (not a list) so the frozen dataclass stays hashable/immutable."""
    subject: str
    email: str = ""
    display_name: str = ""
    is_owner: bool = False
    source: str = "none"  # none | proxy | oidc | token
    groups: tuple[str, ...] = ()


def fresh_groups(groups, stamped_at: datetime | None, max_age_seconds: int,
                 *, now: datetime | None = None) -> tuple[str, ...]:
    """The freshness gate (C3). Return the caller's group snapshot as a tuple IFF the stamp is STRICTLY
    within `max_age_seconds` of now, else () — so a group snapshot is only trusted while it's "as fresh
    as a login would be" (enterprises tune the ceiling DOWN). A NULL stamp (never snapshotted) or an
    empty snapshot → (). Pure/no-DB so it's the single freshness codepath both resolution sites call.

    BOUNDARY (fail-closed `>=`): a stamp exactly AT the ceiling is treated STALE — group access requires
    the snapshot to be strictly younger than `max_age_seconds`. A group snapshot can only ever REMOVE
    access as it ages, so at the exact edge we drop rather than grant (defense-in-depth on the freshness
    control).

    We cannot re-query the IdP per request, so authorization keys on the LAST login's group snapshot
    bounded by this ceiling; past it, group-derived access silently drops until the next login re-stamps
    (fail-closed — a stale snapshot can only REMOVE access, never grant it)."""
    if not groups or stamped_at is None:
        return ()
    now = now or datetime.now(timezone.utc)
    # A snapshot read back from Postgres is tz-aware; guard a naive value defensively (treat as UTC)
    # so the subtraction never raises on a mixed-awareness comparison.
    if stamped_at.tzinfo is None:
        stamped_at = stamped_at.replace(tzinfo=timezone.utc)
    if (now - stamped_at).total_seconds() >= max_age_seconds:
        return ()
    return tuple(groups)


def effective_groups_max_age(settings) -> int:
    """The group-snapshot freshness ceiling (seconds). DEFAULTS to the login absolute-session lifetime
    (`auth_session_absolute_seconds`) — "as fresh as your login validity" — when
    `auth_groups_max_age_seconds` is unset (None); an enterprise sets it explicitly to tune DOWN.
    Duck-typed on `settings` so identity.py needn't import config (avoids an import cycle)."""
    v = getattr(settings, "auth_groups_max_age_seconds", None)
    return v if v is not None else getattr(settings, "auth_session_absolute_seconds")


def canonical_email(raw: str) -> str:
    """The stable, case-folded key for an email (lowercase + strip). Email is case-insensitive at
    every real IdP (the domain always; the local-part in practice), so an invite to `Victim@Corp.io`
    and a later verified login asserting `victim@corp.io` are the SAME human — canonicalizing both the
    invite WRITE and the login EXTRACTION to this key keeps the exact-string linking match aligned so a
    mixed-case invite can't strand forever. Only the email KEY is folded (never a display name), and
    linking stays gated on email_verified, so this doesn't weaken the account-takeover guard."""
    return (raw or "").strip().lower()


def resolve_none() -> Identity:
    """`none` mode: every request is the single implicit owner. No lookup, no credential."""
    return Identity(subject=IMPLICIT_OWNER_SUBJECT, email="", display_name="operator",
                    is_owner=True, source="none")
