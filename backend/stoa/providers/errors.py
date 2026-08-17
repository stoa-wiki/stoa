"""Typed, message-bearing provider errors and the mapping from litellm/provider exceptions.

We match on the exception's class name + status_code rather than importing litellm's exception
types, so the mapper stays decoupled from litellm internals and survives version bumps. Every
error carries a meaningful, actionable message for the user (no raw stack traces)."""
from __future__ import annotations


class ProviderError(Exception):
    """Base for all provider-call failures. The message is user-facing and actionable."""


class ProviderAuthError(ProviderError):
    """Missing/invalid credentials for a provider."""


class ProviderModelNotFoundError(ProviderError):
    """The requested model id is unknown/deprecated for the provider."""


class ProviderUnavailableError(ProviderError):
    """Transient: rate-limited, overloaded, or unreachable. Recoverable → retried."""


class ProviderConfigError(ProviderError):
    """Misconfiguration we can detect before calling out (e.g. no embedder configured)."""


def map_litellm_exception(exc: BaseException, *, provider: str, model: str | None = None,
                          base_url: str | None = None) -> ProviderError:
    """Translate a litellm/provider exception into a typed stoa error with an actionable message."""
    name = type(exc).__name__
    status = getattr(exc, "status_code", None)

    if name in ("AuthenticationError", "PermissionDeniedError") or status in (401, 403):
        return ProviderAuthError(
            f"{provider} rejected the credentials — check the API key / AWS profile in your "
            f"configuration.")
    if name in ("NotFoundError",) or status == 404:
        return ProviderModelNotFoundError(
            f"Model {model or '(unknown)'} is not available on {provider}. Pick another model.")
    # Throttling/429 is checked BEFORE the authz-signature substring below so a genuine
    # rate-limit is always classified retryable first — even in the (theoretical) case where a
    # throttle body happens to contain an "authorized" phrase. Unambiguous by construction.
    if name in ("RateLimitError",) or status == 429:
        return ProviderUnavailableError(
            f"{provider} is rate-limiting requests — this will retry automatically; "
            f"try again shortly if it persists.")
    # Some providers (notably Bedrock via litellm) surface an authorization/permission denial
    # DISGUISED as an APIConnectionError / 5xx whose message carries the AWS authz signature.
    # Left to the connection/5xx branch below it would be mislabeled as a transient
    # "unreachable" error and needlessly retried. Detect the authz signature (after the 429
    # check, before the connection/5xx branch) and map it to the NON-retryable ProviderAuthError
    # with an actionable model-access message. The substrings only appear in genuine access
    # denials, so a real "couldn't reach" error is never caught.
    lowered = str(exc).lower()
    if any(sig in lowered for sig in
           ("is not authorized to perform", "not authorized", "accessdenied")):
        return ProviderAuthError(
            f"{provider} denied access to model {model or '(unknown)'} — the credentials/role "
            f"can't invoke it. Enable the model for this account/region or pick another model.")
    if name in ("APIConnectionError", "Timeout", "APITimeoutError", "ServiceUnavailableError") \
            or (status is not None and status >= 500):
        where = f" at {base_url}" if base_url else ""
        return ProviderUnavailableError(
            f"Couldn't reach {provider}{where}. Check it's running and reachable.")
    return ProviderError(
        f"{provider} call failed: {exc}. Check your model/provider configuration.")
