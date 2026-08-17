"""On-disk layout for a portable brain bundle. Pure functions — no I/O.

The bundle root is the existing per-brain prefix `brains/{brain_id}/`, extended with
`brain.json`, `graph/*.jsonl`, and a human-readable `wiki/` projection. Raw + processed
markdown are already written there by the ingest pipeline (see ingest/pipeline.py)."""
from __future__ import annotations

import uuid

SCHEMA_VERSION = 1

# Page kinds that are a deterministic projection of the graph and are RE-DERIVED on import
# (never read back from disk). Every other kind (today: "answer") is serialized to graph/pages.jsonl
# and restored verbatim.
DERIVED_PAGE_KINDS: frozenset[str] = frozenset({"entity"})

# The graph record files, in FK-safe import order. The vocab tables (F4: entity_types/relation_types)
# come BEFORE nodes/edges because node.canonical_type_id → entity_type.id and
# edge.canonical_relation_id → relation_type.id are real DB FKs; the vocab rows must exist first.
# "entity_types"/"relation_types" (F4) and "chunks" (Contextual Retrieval) are OPTIONAL: present in new
# bundles, absent in older/pre-F bundles — the importer reads each best-effort (_read returns b"" for a
# missing key → load_jsonl(b"") == [] → the pass no-ops, so a legacy bundle imports cleanly).
GRAPH_FILES = ("sources", "entity_types", "relation_types", "nodes", "edges", "claims",
               "pages", "events", "chunks")


def _root(brain_id: uuid.UUID) -> str:
    return f"brains/{brain_id}"


def brain_prefix(brain_id: uuid.UUID) -> str:
    """The storage key prefix under which ALL of a brain's blobs live — raw uploads (`raw/…`),
    processed markdown (`markdown/…`), the derived-artifact caches (`description/`, `genre/`,
    `contextualize/`, `extraction/`, `plan/`), the graph JSONL, the wiki projection, and
    `brain.json`. Enumerating it yields exactly ONE brain's content and nothing else — instance
    settings/credentials never live under a brain prefix, and a sibling brain has a distinct
    fixed-length UUID so its keys can't match. This is BOTH the isolation boundary the
    downloadable-zip export relies on AND the enumeration the erasure path (right-to-purge) walks
    via storage.list_prefix() to delete every blob (see api/routes/brains.delete_brain). Trailing
    slash makes it a true directory boundary (no accidental sibling-prefix match)."""
    return f"{_root(brain_id)}/"


# main's export path calls bundle_prefix(); our erasure path calls brain_prefix() — same boundary.
bundle_prefix = brain_prefix


def brain_json_key(brain_id: uuid.UUID) -> str:
    return f"{_root(brain_id)}/brain.json"


def graph_key(brain_id: uuid.UUID, name: str) -> str:
    return f"{_root(brain_id)}/graph/{name}.jsonl"


def graph_jsonld_key(brain_id: uuid.UUID) -> str:
    """The standards-export artifact: a W3C JSON-LD view of the knowledge graph, written alongside the
    lossless `graph/*.jsonl`. Derived/export-only — it is a read-only MAPPING over the same data and is
    NEVER read back on import (like the `wiki/` projection), so `graph/*.jsonl` stays the source of
    truth. `.jsonld` extension so it never collides with the JSONL graph records."""
    return f"{_root(brain_id)}/graph/graph.jsonld"


def wiki_entity_key(brain_id: uuid.UUID, slug: str) -> str:
    return f"{_root(brain_id)}/wiki/entities/{slug}.md"


def wiki_answer_key(brain_id: uuid.UUID, slug: str) -> str:
    return f"{_root(brain_id)}/wiki/answers/{slug}.md"


def wiki_page_key(brain_id: uuid.UUID, path: str) -> str:
    """The wiki key for a non-derived page whose stored path already includes its subdir
    (e.g. 'answers/x.md' -> brains/{id}/wiki/answers/x.md)."""
    return f"{_root(brain_id)}/wiki/{path}"


def wiki_index_key(brain_id: uuid.UUID) -> str:
    return f"{_root(brain_id)}/wiki/index.md"


def wiki_log_key(brain_id: uuid.UUID) -> str:
    return f"{_root(brain_id)}/wiki/log.md"


def uri_to_key(uri: str | None) -> str | None:
    """Translate a provider URI (file://KEY or s3://BUCKET/KEY) to its bare storage key, so a
    bundle is portable across providers/roots. A value that is already a bare key is returned
    unchanged. None stays None (a Source may have no converted/denoised uri)."""
    if uri is None:
        return None
    if uri.startswith("file://"):
        return uri[len("file://"):]
    if uri.startswith("s3://"):
        rest = uri[len("s3://"):]
        _bucket, _, key = rest.partition("/")
        return key
    return uri


def key_for(storage, key: str) -> str:
    """The provider URI a given bare key would have under `storage`, mirroring how put() builds
    it (file://KEY for filesystem, s3://BUCKET/KEY for S3). Used on import to repopulate the
    Source.*_uri columns in the active provider's scheme without re-writing the bytes."""
    bucket = getattr(storage, "bucket", None)
    if bucket is not None:
        return f"s3://{bucket}/{key}"
    return f"file://{key}"
