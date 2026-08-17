"""Guard: the runtime image proactively applies Debian security updates.

Why this exists — stoa's container inherits its OS packages transitively from the
`python:3.13-slim` base (we install no apt packages of our own). Those base packages
are the source of the periodic "OS container updates required" security findings
(e.g. CVE-2026-34743 in liblzma5). Pinning to the floating `python:3.13-slim` tag only
picks up patches *whenever the base image itself is rebuilt* — a lag we don't control.

The fix is an explicit `apt-get upgrade` layer in the RUNTIME stage: every image build
then pulls the latest Debian-stable security patches for all OS packages, so the image
self-heals on every deploy instead of waiting for the base tag to catch up. This test
guards that layer so nobody silently drops it (which would let the findings return).

It parses the Dockerfile text only — no Docker daemon needed, so it runs in the default
suite. The end-to-end proof that the patched package is actually present lives in the
deploy smoke test (a real image build), per the touch-what-it-tests cadence.
"""
from pathlib import Path

import pytest

# backend/tests/ -> repo root is two parents up from this file's parent.
_DOCKERFILE = Path(__file__).resolve().parents[2] / "backend" / "Dockerfile"


@pytest.fixture(scope="module")
def dockerfile_text() -> str:
    assert _DOCKERFILE.is_file(), f"Dockerfile not found at {_DOCKERFILE}"
    return _DOCKERFILE.read_text()


def _runtime_stage(text: str) -> str:
    """The final (runtime) build stage — everything from the last `FROM` onward.

    We only care that the *runtime* image is patched; an upgrade in the discarded
    frontend/builder stage would not ship to production.
    """
    idx = text.rfind("\nFROM ")
    # rfind gives the newline before the last FROM; if the file starts with FROM, handle 0.
    if idx == -1:
        idx = text.rfind("FROM ")
    return text[idx:]


def test_runtime_stage_applies_apt_security_upgrades(dockerfile_text: str):
    """The runtime stage must run an apt security-upgrade so OS-package CVEs are patched
    on every build, not only when the floating base tag happens to refresh."""
    stage = _runtime_stage(dockerfile_text).lower()
    assert "apt-get update" in stage, (
        "runtime stage must `apt-get update` before upgrading — otherwise apt has no "
        "fresh package index to pull security patches from"
    )
    assert "upgrade" in stage, (
        "runtime stage must apply an apt upgrade (e.g. `apt-get upgrade`) so transitively "
        "inherited base-OS packages (liblzma5 et al.) get their Debian security patches"
    )


def test_runtime_stage_cleans_apt_lists(dockerfile_text: str):
    """The apt layer must clean /var/lib/apt/lists so the security upgrade doesn't bloat
    the image with the package index (kept lean, and no stale index shipped)."""
    stage = _runtime_stage(dockerfile_text).lower()
    assert "/var/lib/apt/lists" in stage, (
        "apt layer should `rm -rf /var/lib/apt/lists/*` in the same RUN to keep the image lean"
    )
