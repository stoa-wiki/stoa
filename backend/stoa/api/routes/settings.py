from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from stoa.api.deps import get_session, get_settings_dep
from stoa.api.schemas import SettingsUpdate, ValidateProviderRequest, ValidateProviderResult
from stoa.auth.deps import current_identity, require_owner
from stoa.auth.identity import Identity
from stoa.providers.catalog import provider_catalog, union_catalog
from stoa.providers.egress_lock import EgressLockError, allowed_prefixes, assert_allowed
from stoa.providers.validate import validate_provider
from stoa.settings_store import (
    configured_providers,
    effective_settings,
    effective_view,
    upsert_settings,
)

router = APIRouter()

# These are INSTANCE-admin routes. They shipped with no auth (red-team CRITICAL) — an unauthenticated
# caller in oidc/proxy mode could read the config AND repoint the instance LLM provider (exfil to an
# attacker key). Reads require any authenticated caller (current_identity → 401 with no credential in
# a non-none mode); credential-touching mutations require the instance owner (require_owner → 403 for
# a logged-in non-owner). none-mode is unaffected: resolve_none() yields is_owner=True.


@router.get("/settings")
def get_settings(session: Session = Depends(get_session),
                 settings=Depends(get_settings_dep),
                 ident: Identity = Depends(current_identity)) -> dict:
    # Effective view (DB overlaid on env) so a fresh instance shows its env-configured defaults,
    # not a blank row. Secrets stay redacted to `<field>_set` booleans.
    view = effective_view(settings, session)
    # OWNER-ONLY, READ-ONLY surface of the approved inference boundary (the egress-lock allowlist).
    # It's an operator control read from the RAW deployment settings (STOA_MODEL_ALLOWED_PREFIXES) —
    # never DB-overlaid and never writable (it's absent from SettingsUpdate + settings_store, so PUT
    # can't set it; it stays env-only, changeable only via redeploy). Populated ONLY for the instance
    # owner (none-mode's implicit owner qualifies); a non-owner never even sees the key. An empty/unset
    # allowlist ⇒ `[]` (feature off) — the frontend renders a calm "no boundary set" line for the owner.
    if ident.is_owner:
        view["model_allowed_prefixes"] = list(allowed_prefixes(settings))
    return view


@router.put("/settings")
def put_settings(body: SettingsUpdate, session: Session = Depends(get_session),
                 settings=Depends(get_settings_dep),
                 ident: Identity = Depends(require_owner)) -> dict:
    upsert_settings(session, body.model_dump(exclude_none=True))
    session.flush()
    return effective_view(settings, session)


@router.get("/models/catalog")
def models_catalog(provider: str | None = None,
                   session: Session = Depends(get_session),
                   settings=Depends(get_settings_dep),
                   ident: Identity = Depends(current_identity)) -> dict:
    # No provider (or "all") → union across the instance's configured providers, each option tagged
    # with its provider (for grouped per-stage dropdowns). A specific provider keeps single-provider
    # behavior (used by the registry's per-provider default/verify flow).
    if provider and provider != "all":
        return provider_catalog(provider)
    return union_catalog(configured_providers(settings, session))


@router.post("/settings/validate-provider", response_model=ValidateProviderResult)
def validate(body: ValidateProviderRequest,
             session: Session = Depends(get_session),
             settings=Depends(get_settings_dep),
             ident: Identity = Depends(require_owner)) -> ValidateProviderResult:
    # Fail-closed egress-lock (default-off): when the deployment names an inference boundary
    # (STOA_MODEL_ALLOWED_PREFIXES), even this owner-only reachability "ping" must NOT reach an
    # off-boundary provider — refuse BEFORE probing (no litellm/httpx call ever fires) with an
    # actionable ok=False. Read from the RAW deployment settings (the boundary is an operator control,
    # not a DB-relaxable managed field). Empty allowlist ⇒ no-op ⇒ Verify behaves EXACTLY as today.
    allow = allowed_prefixes(settings)
    if allow:
        try:
            assert_allowed(body.model, allow)
        except EgressLockError as exc:
            return ValidateProviderResult(ok=False, message=str(exc), models=None)
    eff = effective_settings(settings, session)
    # Freshly-typed body creds win; fall back to the stored effective config for any omitted, so a
    # brain-scope check (which sends no creds) validates against the keys actually in force at runtime
    # (deps.get_llm_dep resolves the same effective settings). Read-only cred use — never returned.
    merged = {
        "openai_api_key": body.openai_api_key or eff.openai_api_key,
        "anthropic_api_key": body.anthropic_api_key or eff.anthropic_api_key,
        "google_api_key": body.google_api_key or eff.google_api_key,
        "bedrock_api_key": body.bedrock_api_key or eff.bedrock_api_key,
        "ollama_base_url": body.ollama_base_url or eff.ollama_base_url,
        "aws_region": body.aws_region or eff.aws_region,
    }
    creds = {k: v for k, v in merged.items() if v}
    # Pass the boundary through too (suspenders behind the early-return belt above): validate_provider
    # stamps it onto its ModelConfig so the dispatch-level guard refuses an off-boundary probe even if
    # this route's pre-check is ever removed. Empty allowlist → byte-identical.
    ok, msg, models = validate_provider(provider=body.provider, model=body.model, mode=body.mode,
                                        creds=creds, allowed_prefixes=allow)
    return ValidateProviderResult(ok=ok, message=msg, models=models)
