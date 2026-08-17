"""Persistence + overlay for the single InstanceSettings row.

effective_settings(env, session) returns a Settings copy with the DB row's non-empty managed fields
overlaid on env — so the UI can change provider/models with no restart, while unset DB fields keep
their env value. Credentials are redacted on read (redacted_view) and masked placeholders are stripped
on write so a redaction round-trip never erases a stored secret.

API contract (for the Phase-3b frontend): redacted_view emits the plain fields verbatim plus a
`<cred>_set: bool` for each credential (never the secret itself) — shape
`{llm_provider, ollama_base_url, aws_region, model_*, openai_api_key_set, anthropic_api_key_set,
google_api_key_set, bedrock_api_key_set}`. The frontend renders a set key as the mask `********`; if the user leaves it
untouched it sends that mask back, and upsert_settings treats it as "unchanged" (a no-op).
"""
from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.models import InstanceSettings

_CRED_FIELDS = ("openai_api_key", "anthropic_api_key", "google_api_key", "bedrock_api_key")
_PLAIN_FIELDS = ("llm_provider", "ollama_base_url", "aws_region",
                 "model_describe", "model_extract", "model_reconcile", "model_chat", "model_embed",
                 "model_reranker")
_ALL_FIELDS = _CRED_FIELDS + _PLAIN_FIELDS
_MASK = "********"  # client→server input sentinel: the frontend renders this for a set key; sending
# it back is a no-op (upsert never overwrites a stored secret with the mask). NOT emitted on read.


def get_settings_row(session: Session) -> InstanceSettings:
    """The single settings row (id=1), creating a blank one if absent.

    The blank-row insert runs in a SAVEPOINT so that a concurrent first-request race (two requests
    both see no row and both INSERT id=1) doesn't poison the outer transaction: the loser's PK
    collision rolls back only the savepoint, then we re-fetch the winner's row."""
    row = session.get(InstanceSettings, 1)
    if row is None:
        try:
            with session.begin_nested():
                row = InstanceSettings(id=1)
                session.add(row)
        except IntegrityError:
            row = session.get(InstanceSettings, 1)  # a concurrent request won the insert
    return row


def upsert_settings(session: Session, values: dict) -> InstanceSettings:
    """Set the managed fields from `values` (only known fields; unknown keys ignored). A credential
    whose value is the mask placeholder (or empty) is left unchanged — so the UI can send back the
    redacted form without erasing the secret."""
    row = get_settings_row(session)
    for field in _ALL_FIELDS:
        if field not in values:
            continue
        val = values[field] or ""
        if field in _CRED_FIELDS and (val == _MASK or val == ""):
            continue  # don't overwrite a stored secret with a mask/blank
        setattr(row, field, val)
    return row


def effective_settings(env: Settings, session: Session) -> Settings:
    """env Settings with the DB row's non-empty managed fields overlaid (DB wins; blank DB = keep env)."""
    row = get_settings_row(session)
    update: dict = {}
    for field in _ALL_FIELDS:
        val = getattr(row, field, "") or ""
        if val:
            update[field] = val
    return env.model_copy(update=update) if update else env


def redacted_view(row: InstanceSettings) -> dict:
    """API-safe view: plain fields verbatim, each credential reduced to a `<field>_set` boolean.
    The secret value itself is NEVER included."""
    view: dict = {f: getattr(row, f, "") or "" for f in _PLAIN_FIELDS}
    for f in _CRED_FIELDS:
        view[f"{f}_set"] = bool(getattr(row, f, "") or "")
    return view


def configured_providers(env: Settings, session: Session) -> list[str]:
    """Which providers have a usable credential in the EFFECTIVE config (DB overlaid on env), in a
    stable display order. A present credential = "configured" (reachability is a separate Verify /
    runtime concern). bedrock = aws_region or bedrock_api_key; openai/anthropic = their key;
    ollama = its base url."""
    eff = effective_settings(env, session)
    out: list[str] = []
    if eff.aws_region or eff.bedrock_api_key:
        out.append("bedrock")
    if eff.openai_api_key:
        out.append("openai")
    if eff.anthropic_api_key:
        out.append("anthropic")
    if eff.google_api_key:
        out.append("google")
    if eff.ollama_base_url:
        out.append("ollama")
    return out


def effective_view(env: Settings, session: Session) -> dict:
    """The redacted view computed over the EFFECTIVE config (DB row overlaid on env), so the
    Settings UI shows what's actually in force on a fresh instance — e.g. the env-configured
    provider/region/models and which credentials env supplies — not a blank DB row. Secrets are
    still never included (creds reduce to `<field>_set` booleans). DB values win over env."""
    eff = effective_settings(env, session)
    view: dict = {f: getattr(eff, f, "") or "" for f in _PLAIN_FIELDS}
    for f in _CRED_FIELDS:
        view[f"{f}_set"] = bool(getattr(eff, f, "") or "")
    return view
