"""Render the human-readable, OKF-conformant `wiki/` projection of a brain. Pure functions.

OKF v0.1 conformance: a directory of markdown files, one concept per file, a required `type`
frontmatter field, and optional index.md/log.md. Bodies keep Obsidian [[wikilinks]] (a known
minor deviation from OKF's plain-markdown links).

This module is the Obsidian-native on-disk projection. Strictly-conformant OKF v0.2 emission
(relative standard-markdown links + v0.2 provenance frontmatter, for OKF-tool interop) lives in
`bundle/okf_export.py` — the `format=okf` export."""
from __future__ import annotations

import yaml


def render_okf_page(*, node_type: str, node_id: str, title: str, source_titles: list[str],
                    created: str | None, updated: str | None, body: str) -> str:
    """Prepend OKF YAML frontmatter to a rendered entity-page body. `body` is the frontmatter-free
    markdown from render_entity_page_from_db (already has headings + wikilinks)."""
    fm = {
        "type": node_type,          # REQUIRED by OKF
        "id": node_id,              # stable opaque id (for Obsidian / round-trip)
        "title": title,
        "sources": source_titles,
        "created": created,
        "updated": updated,
    }
    fm_text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm_text}\n---\n\n{body}"


def render_index(pages: list[tuple[str, str]]) -> str:
    """OKF index.md catalog. `pages` is (path, kind) in path order."""
    lines = ["# Index", "", "The catalog of pages in this brain.", ""]
    for path, kind in pages:
        lines.append(f"- [{path}]({path}) — {kind}")
    return "\n".join(lines).strip() + "\n"


def render_log(events: list[tuple[str, str, str]]) -> str:
    """OKF log.md chronological record. `events` is (date, kind, summary), newest first."""
    lines = ["# Log", "", "Chronological record of changes to this brain.", ""]
    for date, kind, summary in events:
        lines.append(f"- {date} — [{kind}] {summary}")
    return "\n".join(lines).strip() + "\n"
