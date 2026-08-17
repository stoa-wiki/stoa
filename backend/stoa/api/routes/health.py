from fastapi import APIRouter, Depends

from stoa.api.deps import get_settings_dep
from stoa.config import Settings

router = APIRouter()


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.get("/instance")
def instance_config(settings: Settings = Depends(get_settings_dep)) -> dict:
    """Public instance-capability doc. Booleans/enums ONLY, never secrets — like /auth/config.

    Exposes the EXPLICIT hosting edition (local / self-hosted / managed) so the SPA's LocationBadge
    can tell the honest truth about where a brain's data lives. It is NEVER auto-detected: this is
    whatever the operator (or an automated control plane) set via STOA_HOSTING_EDITION, defaulting to
    the honest "self-hosted" fallback for a real deployment.

    Also exposes `nav_links` — an optional, operator-configured list of extra top-bar links
    ({label, href}), read-only like the edition. Default EMPTY (env unset) so the top bar renders
    exactly as today; an outer shell sets STOA_NAV_LINKS to inject its own links generically."""
    return {
        "hosting_edition": settings.hosting_edition,
        "nav_links": [link.model_dump() for link in settings.nav_links],
    }
