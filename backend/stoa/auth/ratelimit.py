"""Rate limiting for the auth / OAuth endpoints.

Brute-force, DoS and open-DCR abuse (RFC 7591 lets anyone POST /register) all target the small set
of pre-auth endpoints an OAuth AS exposes. This is an in-process token-bucket limiter, with generous
defaults tuned to protect those surfaces without hindering real use.

Single-instance / in-process by design: the `RateLimiter` interface is the SEAM for a shared
(Redis) limiter — swap the backing store, keep the surface. Thread-safe
because FastAPI runs sync handlers + Starlette middleware across a threadpool.

KEYING — honest scope (read before trusting the word "per-IP"). The limiter keys on
`request.client.host` — the peer IP *as the app sees it*, and NEVER on X-Forwarded-For / X-Real-IP
(a client can spoof those to rotate its key and bypass the limit). What `request.client.host`
actually resolves to depends on the deployment:
  - Direct / local serving: it IS the real client IP → a true per-IP cap.
  - Behind the deployed CloudFront→ALB→Fargate topology: uvicorn runs with the default
    proxy_headers + forwarded_allow_ips=127.0.0.1, and the ALB connects from a VPC private IP (not
    127.0.0.1), so uvicorn does NOT rewrite client.host from the forwarded header — client.host is
    the ALB node's private IP. All external clients therefore collapse into ~one bucket per surface,
    making this an AGGREGATE (near-global) per-surface cap, NOT a true per-IP cap.
This is still correct for the goal — it caps DoS / DCR-flood volume and fails safe — and XFF
genuinely cannot spoof it. But it is honestly an aggregate cap in production today. TRUE per-IP
limiting needs a trusted-proxy XFF-parsing mode at the CloudFront→ALB edge (CloudFront sets a
trusted header; parse the client IP only from the known ALB hop) — deferred as a follow-up
hardening item, NOT built here, and NOT enabled by trusting X-Forwarded-* by
default (that would reopen the spoof). This matches stoa's standing "never trust X-Forwarded-* by
default" stance (see csrf.py `_public_origin`).
"""

from __future__ import annotations

import threading
import time

from fastapi import HTTPException, Request, status


class TokenBucket:
    """In-process token bucket keyed by an arbitrary string (per-IP / per-identity). Single-instance;
    the interface is the seam for a shared Redis limiter. Thread-safe (FastAPI
    runs sync handlers + Starlette middleware across a threadpool)."""

    def __init__(self, capacity: int, refill_per_sec: float) -> None:
        self._cap = capacity
        self._refill = refill_per_sec
        # TODO(follow-up): _state grows unbounded — one entry per distinct key, never evicted.
        # A non-issue at demo scale (a handful of surfaces × few peers) and self-limiting once the
        # real deploy collapses external clients to the ALB peer (see module docstring). Idle-eviction
        # / TTL comes free with the documented Redis seam (a shared limiter expires idle keys natively).
        self._state: dict[str, tuple[float, float]] = {}  # key -> (tokens, last_monotonic_ts)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        # monotonic(), not time(): this measures an ELAPSED interval for refill. A wall-clock NTP
        # step-back would make (now - last) negative → transient over-throttle; monotonic never
        # goes backwards, so elapsed is always >= 0.
        now = time.monotonic()
        with self._lock:
            tokens, last = self._state.get(key, (float(self._cap), now))
            tokens = min(self._cap, tokens + (now - last) * self._refill)
            if tokens < 1.0:
                self._state[key] = (tokens, now)
                return False
            self._state[key] = (tokens - 1.0, now)
            return True


# The rate-limited surfaces. "register" is the open-DCR abuse surface (RFC 7591 — anyone may POST
# /register pre-auth), so it's capped HARDEST. Keys map surface -> (capacity_attr, refill_per_min_attr).
_SURFACES: dict[str, tuple[str, str]] = {
    "register": ("ratelimit_register_capacity", "ratelimit_register_refill_per_min"),
    "token": ("ratelimit_token_capacity", "ratelimit_token_refill_per_min"),
    "authorize": ("ratelimit_authorize_capacity", "ratelimit_authorize_refill_per_min"),
    "login": ("ratelimit_login_capacity", "ratelimit_login_refill_per_min"),
}


class RateLimiter:
    """A registry of named token buckets, one per rate-limited surface, built from settings.

    Instantiated ONCE in create_app and stashed on `app.state.rate_limiter`; both the root-endpoint
    middleware and the /login dependency read it from there. Capacities/refills come from settings
    (tunable + testable) rather than hardcoded module constants."""

    def __init__(self, settings) -> None:  # noqa: ANN001 — stoa.config.Settings (avoid import cycle)
        # none-mode parity: stay OFF in none-mode too, so the single-user path is byte-identical.
        # (The AS-gated middleware is already inert off the AS path, but the /login dep runs before
        # the 404 — without this a >burst run of GET /login would 429 where it used to 404.)
        self.enabled: bool = bool(settings.ratelimit_enabled) and settings.auth_mode != "none"
        self.retry_after: int = int(settings.ratelimit_retry_after_seconds)
        # refill_per_sec = refill_per_min / 60 (settings express the sustained rate per MINUTE).
        self._buckets: dict[str, TokenBucket] = {
            surface: TokenBucket(
                capacity=int(getattr(settings, cap_attr)),
                refill_per_sec=float(getattr(settings, refill_attr)) / 60.0,
            )
            for surface, (cap_attr, refill_attr) in _SURFACES.items()
        }

    def check(self, surface: str, key: str) -> bool:
        """True = allowed, False = over the limit for this surface+key. Fail-OPEN on an unknown
        surface or when disabled: never accidentally lock out a surface we didn't mean to limit."""
        if not self.enabled:
            return True
        bucket = self._buckets.get(surface)
        if bucket is None:
            return True
        return bucket.allow(key)


def client_key(request: Request) -> str:
    """The limiter key: `request.client.host` — the peer IP AS THE APP SEES IT, never a spoofable
    X-Forwarded-* header. Behind the deployed CloudFront→ALB this is the ALB's private IP, so the
    key is effectively per-surface-aggregate, not per-client — see the module docstring's KEYING note
    for the full honest scope. Falls back to a constant when the peer is unknown (ASGI edge cases) so
    a missing peer collapses to one shared bucket rather than an un-limited free-for-all."""
    client = request.client
    return f"ip:{client.host}" if client and client.host else "ip:unknown"


def rate_limit(surface: str):
    """FastAPI dependency factory. Returns a dependency that reads the app's RateLimiter, keys on the
    client IP, and raises 429 (+ Retry-After) when the surface's bucket is exhausted. A no-op when
    rate limiting is disabled or no limiter is installed (so none-mode / disabled paths are unaffected)."""
    # Fail FAST at app-construction time on a typo'd surface (e.g. rate_limit("signin")) — a bad name
    # would otherwise silently disable limiting on that route forever (check() fails open at runtime).
    assert surface in _SURFACES, f"unknown rate-limit surface {surface!r}"

    def _dep(request: Request) -> None:
        limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        if limiter is None or not limiter.enabled:
            return
        if not limiter.check(surface, client_key(request)):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please slow down.",
                headers={"Retry-After": str(limiter.retry_after)},
            )

    return _dep
