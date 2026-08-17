"""Fail-closed egress-lock: a config-driven model-string allowlist that keeps ALL inference on the
approved boundary. Generic (no AWS-isms) — the operator names the litellm provider prefixes their
deployment is allowed to reach (e.g. ``bedrock/,local/``); anything else is refused BEFORE it can be
dispatched, so a confidential deployment can't be pointed off-boundary by a per-brain model override,
an env/instance model string, or a pre-existing stored value.

DEFAULT-OFF: an empty/unset allowlist ⇒ the feature is disabled ⇒ ``assert_allowed`` is a no-op ⇒ the
single-user / self-host engine is byte-identical. It is enforced at TWO points (defense-in-depth):
  * the WRITE path (PUT /brains/{id}/models) rejects an off-boundary override with a 422; and
  * DISPATCH (LiteLLMProvider + HostedReranker), the last line before litellm, catching an off-boundary
    string from ANY source.

NOTE (minor, intentional over-restriction): when locked, a ``local/`` model (e.g. an on-CPU FlashRank
reranker or a fastembed embedder) must be named in the allowlist to be SET via the write-path even
though it never egresses — so an operator who wants local models includes ``local/`` in the list. At
DISPATCH local models are never checked (they branch away before litellm and never leave the box), so
this only ever bites the write/verify surfaces, never a running local inference.

Pure config/string logic — no network, no LLM call, no imports beyond Settings typing.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from stoa.config import Settings


class EgressLockError(ValueError):
    """A model string was refused because its provider prefix isn't on the configured boundary
    allowlist. A ValueError subclass on purpose: the LLM seam's structured path re-raises ValueError
    RAW (``except ValueError: raise``), so this surfaces as a controlled boundary refusal rather than
    being masked as a mapped provider error — and the API layer renders it as a 422."""


def allowed_prefixes(settings: "Settings") -> tuple[str, ...]:
    """The configured boundary allowlist as a tuple of litellm provider prefixes, parsed from
    ``STOA_MODEL_ALLOWED_PREFIXES`` (comma-separated, e.g. ``"bedrock/,local/"``). Whitespace is
    trimmed and empty entries dropped. Empty/unset ⇒ ``()`` ⇒ the feature is OFF (byte-identical)."""
    raw = getattr(settings, "model_allowed_prefixes", "") or ""
    return tuple(p.strip() for p in raw.split(",") if p.strip())


def assert_allowed(model: str | None, allow: tuple[str, ...]) -> None:
    """Refuse to let ``model`` off the boundary unless its provider prefix is on ``allow``.

    Contract:
      * ``allow`` empty ⇒ feature disabled ⇒ no-op (anything passes; byte-identical default).
      * ``model`` None/empty ⇒ nothing to dispatch ⇒ no-op (an unset stage isn't an egress).
      * else raise ``EgressLockError`` unless ``model`` startswith one of the allowed prefixes.
    Case-sensitive prefix match on the provider segment — litellm prefixes are lowercase, so a case
    flip must not sneak past the boundary."""
    if not allow:
        return
    if not model:
        return
    if not model.startswith(allow):   # str.startswith accepts a tuple of prefixes
        raise EgressLockError(
            f"model {model!r} is off the approved inference boundary — this deployment allows only "
            f"models whose provider prefix is one of {list(allow)} "
            f"(set via STOA_MODEL_ALLOWED_PREFIXES). Refused before dispatch (fail-closed egress-lock).")
