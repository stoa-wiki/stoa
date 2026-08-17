"""Failure classification + backoff for ingestion retries.

Pure functions, no I/O — trivially unit-testable. `is_recoverable` uses an explicit
ALLOWLIST: only known-transient failures auto-retry; everything else is fatal (safe by
default — a genuinely broken document never burns retries). Backoff is AWS's recommended
full-jitter exponential.
"""
from __future__ import annotations

import random
from collections.abc import Callable

from botocore.exceptions import BotoCoreError, ClientError

# AWS error codes that mean "try again later" (throttling + transient service errors).
_RECOVERABLE_AWS_CODES = {
    "ThrottlingException", "Throttling", "ThrottledException", "RequestThrottledException",
    "TooManyRequestsException", "ProvisionedThroughputExceededException", "SlowDown",
    "RequestLimitExceeded", "ServiceUnavailableException", "ServiceUnavailable",
    "InternalServerError", "InternalError", "ModelTimeoutException", "RequestTimeout",
    "RequestTimeoutException",
}
# Python builtin/connection errors that are transient.
_RECOVERABLE_TYPES = (ConnectionError, TimeoutError)


def is_recoverable(exc: BaseException) -> bool:
    """True only for known-transient failures (auto-retry). Everything else is fatal."""
    # Typed provider errors classify themselves: ProviderUnavailableError is the transient one
    # (rate-limit / unreachable / 5xx) and self-heals on retry; auth / model-not-found / config
    # errors will NOT fix on retry, so surface them immediately. Local import avoids any
    # import-cycle risk between ingest and providers.
    from stoa.providers.errors import ProviderError, ProviderUnavailableError
    if isinstance(exc, ProviderUnavailableError):
        return True
    if isinstance(exc, ProviderError):
        # auth / model-not-found / config errors won't fix on retry
        return False
    if isinstance(exc, ClientError):
        code = (exc.response.get("Error") or {}).get("Code", "")
        if code in _RECOVERABLE_AWS_CODES:
            return True
        http = (exc.response.get("ResponseMetadata") or {}).get("HTTPStatusCode", 0)
        return http in (500, 502, 503, 504)
    # botocore connection/timeout errors (ConnectTimeoutError, EndpointConnectionError, ...).
    # Substring match is deliberately broad so new transient types are absorbed without code
    # changes; the rare false positive (e.g. a misconfigured endpoint) only wastes retries,
    # never causes incorrect results.
    if isinstance(exc, BotoCoreError):
        name = type(exc).__name__.lower()
        return any(k in name for k in ("timeout", "connection", "endpoint"))
    return isinstance(exc, _RECOVERABLE_TYPES)


def backoff_delay(attempt: int, *, base: float, cap: float,
                  rand: Callable[[], float] = random.random) -> float:
    """Full-jitter exponential backoff: random(0,1) * min(cap, base * 2**attempt).
    `attempt` starts at 0 for the first retry. `rand` is injected for deterministic tests."""
    return rand() * min(cap, base * (2 ** attempt))
