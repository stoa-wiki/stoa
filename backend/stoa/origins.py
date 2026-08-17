from __future__ import annotations

from urllib.parse import urlsplit


def origin_of(url: str) -> str:
    """Return the scheme://host[:port] origin of `url`, or "" if it has no scheme+host.
    Used only to derive the ADVERTISED discovery-metadata base — never for enforcement."""
    if not url:
        return ""
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"
