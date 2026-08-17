"""Canonical ingest-progress stage ids — the single source of truth on the backend.

These string ids are the contract between the backend (which writes IngestJob.stage)
and the frontend checklist. The frontend mirrors them in `frontend/src/api/stages.ts`;
keep the two in sync. `tests/test_stages.py` guards against drift on the Python side.
"""
from __future__ import annotations


class Stage:
    # Analyze pipeline (stoa.ingest.pipeline.ingest)
    STORE_RAW = "store_raw"
    CONVERT = "convert"
    DESCRIBE = "describe"      # one-line source description (user text or auto-generated)
    DENOISE = "denoise"
    CHUNK = "chunk"
    CONTEXTUALIZE = "contextualize"  # per-chunk situating blurb (Contextual Retrieval)
    EXTRACT = "extract"
    RECONCILE = "reconcile"
    RENDER_PAGES = "render_pages"
    STAGING = "staging"        # review mode: stash the staged plan
    # Commit / approve (stoa.ingest.pipeline.commit_staged -> _commit)
    LOAD_STAGED = "load_staged"
    EMBED = "embed"            # embed nodes/chunks/pages + write graph
    # Terminal
    DONE = "done"
    ERROR = "error"


# Ordered stage sequences per job kind, used to render the frontend checklist. Backend
# pipeline code emits these via ProgressReporter.stage(...). The terminal DONE/ERROR are
# not part of the checklist (they flip the whole job state), so they are omitted here.
ANALYZE_STAGES = [
    Stage.STORE_RAW, Stage.CONVERT, Stage.DESCRIBE, Stage.DENOISE, Stage.CHUNK,
    Stage.CONTEXTUALIZE, Stage.EXTRACT, Stage.RECONCILE, Stage.RENDER_PAGES, Stage.EMBED,
]
ANALYZE_REVIEW_STAGES = [
    Stage.STORE_RAW, Stage.CONVERT, Stage.DESCRIBE, Stage.DENOISE, Stage.CHUNK,
    Stage.CONTEXTUALIZE, Stage.EXTRACT, Stage.RECONCILE, Stage.RENDER_PAGES, Stage.STAGING,
]
COMMIT_STAGES = [Stage.LOAD_STAGED, Stage.EMBED]
REANALYZE_STAGES = [Stage.EXTRACT, Stage.RECONCILE, Stage.RENDER_PAGES, Stage.STAGING]
REEMBED_STAGES = [Stage.EMBED]  # re-embed reuses the EMBED stage id (no new frontend stage)

# Flat list of every non-terminal stage id, for drift-guarding against the frontend mirror.
ALL_STAGE_IDS = [
    Stage.STORE_RAW, Stage.CONVERT, Stage.DESCRIBE, Stage.DENOISE, Stage.CHUNK,
    Stage.CONTEXTUALIZE, Stage.EXTRACT,
    Stage.RECONCILE, Stage.RENDER_PAGES, Stage.STAGING, Stage.LOAD_STAGED, Stage.EMBED,
]
