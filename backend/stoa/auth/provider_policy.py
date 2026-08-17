"""Per-connection OIDC claim-policy (foundation module).

Different identity providers put the SAME logical claim under DIFFERENT keys. Standard OIDC uses
`email`/`sub`/`name`/`groups`, but an enterprise federation may emit e.g. `mail`/`guid`/`cn`/`roles`
(Azure AD / ADFS-style), so a self-hosted stoa needs to map each connection's real claim NAMES onto
the four stoa cares about. A `ProviderPolicy` captures that per-slug mapping plus an optional
`trust_email` flag (the Keycloak "Trust Email" pattern: some connections authenticate against a
directory that has no `email_verified` claim, yet the operator KNOWS every address there is real).

Config model mirrors the multi-provider registry (providers_registry.build_registry): per-slug
config that pydantic Settings can't declare for arbitrary slugs is read straight from `os.environ`,
here as `STOA_AUTH_OIDC_<SLUG>_{EMAIL,SUBJECT,NAME,GROUPS}_CLAIM` and `..._TRUST_EMAIL`.

SECURITY (load-bearing — a whole login path leans on this):
- `trust_email` DEFAULTS OFF. It is a deliberate, per-connection operator override, never implicit. It
  is ALSO fail-closed-gated at BOOT (stoa.auth.config.validate_auth_config): turning it on requires the
  connection to declare a non-empty owned-email-domain list (`STOA_AUTH_OIDC_<SLUG>_EMAIL_DOMAINS`) AND
  a non-empty owner allowlist, and it is REFUSED outright in a pooled/managed deployment.
- The trust-email coercion is DOMAIN-SCOPED: it only vouches for an address whose domain is in the
  connection's `email_domains` (the operator's assertion of the namespace it actually owns). An
  out-of-domain address stays at the IdP's asserted `email_verified` (never coerced), which closes the
  account-linking/invite-merge takeover at the SOURCE — a trust-email connection can no longer coerce a
  foreign-domain email to "verified" and consume an invite / link into an account it never proved.
- The coercion runs on the CANONICALIZED email, so a whitespace-only / empty address
  (`canonical_email("   ") == ""`, no `@`) can NEVER be coerced to "verified" — trust-email only vouches
  for a real, in-namespace address, it can't manufacture one. Verification still flows through the
  shared fail-closed `coerce_verified` (from stoa.auth.oidc), so a provider-asserted `email_verified` is
  honored exactly as elsewhere and `trust_email` only ever ADDS verification for an in-domain non-empty
  address, never removes.

This module is pure logic (env → policies; policy.apply(userinfo) → normalized claims). It does NOT
touch the registry, linking, or the login callback — those wire it in a later task.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from stoa.auth.identity import canonical_email
from stoa.auth.oidc import coerce_verified


@dataclass(frozen=True)
class NormalizedClaims:
    """The four claims stoa cares about, extracted+normalized from a provider's userinfo/id_token.
    `email` is CANONICALIZED (lowercase + strip); `email_verified` is the fail-closed strict bool
    (provider assertion, optionally OR'd with a trust-email override on a non-empty email); `groups`
    is always a list[str] (possibly empty)."""
    subject: str
    email: str
    name: str
    email_verified: bool
    groups: list[str] = field(default_factory=list)


def _email_in_domains(email: str, domains: tuple[str, ...]) -> bool:
    """True iff `email`'s domain (the part after the LAST `@`, lowercased) is in `domains`. An empty
    email or one with no `@` → False (fail-closed: trust-email can never coerce a non-address). Keying
    on the LAST `@` means an address with an embedded `@` is scoped by its REAL domain, not a spoofable
    prefix. `domains` is expected already-lowercased (build_policies lowercases); comparing a lowercased
    domain keeps the match case-insensitive."""
    if not email or "@" not in email:
        return False
    return email.rsplit("@", 1)[1].lower() in domains


def _as_list(value: object) -> list[str]:
    """Normalize a groups/roles claim into a list[str]. Providers are inconsistent: a JSON array, a
    single scalar, a comma-delimited string, or absent. list → each element stringified, STRIPPED, and
    kept only if non-empty (symmetric with the comma-string branch and the route, which both strip — so
    `["  eng  "]` stores/matches as "eng"); comma-string → split+strip (drops empties); None/"" → [];
    any other scalar → single-element list."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [s for item in value if item and (s := str(item).strip())]
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(value)]


@dataclass(frozen=True)
class ProviderPolicy:
    """Per-connection mapping of provider claim NAMES onto stoa's four claims, plus the optional
    (default-OFF) trust-email override and its owned-email-domain list. The email/subject/name defaults
    are the standard OIDC claim names, so a provider that speaks vanilla OIDC needs no configuration for
    identity resolution.

    `groups_claim` is DIFFERENT: it defaults to None (UNSET). Group CAPTURE is strictly OPT-IN — groups
    are snapshotted onto the identity row ONLY when an operator explicitly names a groups claim
    (`STOA_AUTH_OIDC_<SLUG>_GROUPS_CLAIM`). A deployment whose IdP happens to emit a standard `groups`
    claim therefore does NOT start collecting group data on every login unless the operator asks for it —
    keeping the default path byte-identical to pre-group-sharing (no group query, no write, no stamp).

    `email_domains` is the connection's assertion of the email namespace it OWNS (the domains a real
    enterprise IdP controls, e.g. `("corp.io",)` for Amazon Federate), superseding the old domain-less
    `email_namespace_owner` boolean. It has TWO teeth:
      1. It SCOPES the trust-email coercion in `apply`: trust-email coerces email_verified=true ONLY for
         an address whose domain is in this list. A domain-less capability could coerce an OUT-of-
         namespace email (whose domain the operator does NOT own) to verified, and account-linking keys
         on a GLOBAL verified email, so a foreign-domain address could consume an invite / link into an
         account it never proved — closed here at the coercion source.
      2. It GATES trust-email at boot (see stoa.auth.config): a non-empty list is required, IS the
         namespace-ownership assertion, and is refused in a pooled/managed deployment.
    Default EMPTY, so the gate/scope is inert until an operator opts in."""
    email_claim: str = "email"
    subject_claim: str = "sub"
    name_claim: str = "name"
    groups_claim: str | None = None
    trust_email: bool = False
    email_domains: tuple[str, ...] = ()

    def apply(self, userinfo: dict) -> NormalizedClaims:
        """Map a provider's raw userinfo onto NormalizedClaims. `subject` is required (KeyError if the
        configured subject claim is absent — a subject-less login is caught upstream). `email` is
        canonicalized; `name` falls back email → subject; `email_verified` is the shared fail-closed
        coercion, then trust-email OR'd IN only for a non-empty canonical email whose domain is in this
        connection's owned `email_domains` (out-of-domain stays IdP-asserted). `groups` is captured ONLY
        when a groups claim is configured (opt-in, default-off); with no groups_claim it yields [] cleanly
        (no read of `userinfo.get(None)`) → byte-identical to pre-group-sharing."""
        subject = str(userinfo[self.subject_claim])
        email = canonical_email(userinfo.get(self.email_claim, ""))
        name = userinfo.get(self.name_claim, email or subject)
        email_verified = coerce_verified(userinfo.get("email_verified", False))
        email_verified = email_verified or (
            self.trust_email and _email_in_domains(email, self.email_domains))
        groups = _as_list(userinfo.get(self.groups_claim)) if self.groups_claim else []
        return NormalizedClaims(subject=subject, email=email, name=name,
                                email_verified=email_verified, groups=groups)


def _truthy_env(value: str | None) -> bool:
    """Env boolean, matching the registry's convention: only "true"/"1" (case-insensitive) count."""
    return (value or "").strip().lower() in ("true", "1")


def _parse_domains(value: str | None) -> tuple[str, ...]:
    """Parse a comma-separated owned-email-domain list: lowercased + stripped, empty entries dropped,
    order preserved. Unset/empty → (). Mirrors providers_registry's per-slug comma-split convention."""
    return tuple(part.strip().lower() for part in (value or "").split(",") if part.strip())


def build_policies(slugs: list[str]) -> dict[str, ProviderPolicy]:
    """Build one ProviderPolicy per slug, reading each connection's claim-name overrides + trust-email
    flag + owned-email-domain list from the environment:
    `STOA_AUTH_OIDC_<SLUG>_{EMAIL,SUBJECT,NAME,GROUPS}_CLAIM`, `STOA_AUTH_OIDC_<SLUG>_TRUST_EMAIL`, and
    `STOA_AUTH_OIDC_<SLUG>_EMAIL_DOMAINS` (comma-separated). Any unset key falls back to the
    ProviderPolicy default (the standard OIDC claim name for email/subject/name; trust_email False;
    email_domains ()). GROUPS_CLAIM defaults to None/UNSET (an empty value is treated as unset too), so
    group capture is strictly opt-in — a deployment starts snapshotting groups ONLY when the operator
    names the claim. Mirrors providers_registry's per-slug env reads."""
    policies: dict[str, ProviderPolicy] = {}
    for slug in slugs:
        env = slug.upper()
        policies[slug] = ProviderPolicy(
            email_claim=os.environ.get(f"STOA_AUTH_OIDC_{env}_EMAIL_CLAIM", "email"),
            subject_claim=os.environ.get(f"STOA_AUTH_OIDC_{env}_SUBJECT_CLAIM", "sub"),
            name_claim=os.environ.get(f"STOA_AUTH_OIDC_{env}_NAME_CLAIM", "name"),
            # None default (empty → None too): group capture is opt-in, byte-identical when unset.
            groups_claim=os.environ.get(f"STOA_AUTH_OIDC_{env}_GROUPS_CLAIM") or None,
            trust_email=_truthy_env(os.environ.get(f"STOA_AUTH_OIDC_{env}_TRUST_EMAIL")),
            email_domains=_parse_domains(os.environ.get(f"STOA_AUTH_OIDC_{env}_EMAIL_DOMAINS")),
        )
    return policies
