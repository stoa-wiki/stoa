"""Ingest a corpus directory into a throwaway brain for an eval run, and tear it down.

The label for each source is its filename (matches `relevant_source_ids` in queries.yaml).
Uses the real ingest pipeline so the brain under eval is built exactly as a user's would be.
"""
from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.eval.usage import usage_capture, UsageTotals
from stoa.ingest.pipeline import ingest
from stoa.ingest.retry import backoff_delay, is_recoverable
from stoa.models import Brain, Source
from stoa.providers.document import get_converter
from stoa.providers.llm import LLMProvider
from stoa.providers.models import default_embedder
from stoa.providers.storage import get_storage
from stoa.repository import create_brain

_SUPPORTED = {".md", ".txt", ".pdf", ".docx", ".pptx", ".xlsx"}


def _is_corpus_file(path) -> bool:
    """True for an ingestable corpus document. Skips non-files, unsupported suffixes, and notes/
    helper files prefixed with '_' or '.' (e.g. a `_BRIDGES.md` planning note co-located with the
    corpus must NOT be ingested — it would leak gold answers — nor affect the ingest fingerprint)."""
    return (path.is_file() and path.suffix.lower() in _SUPPORTED
            and not path.name.startswith(("_", ".")))


@dataclass
class CorpusResult:
    brain_id: uuid.UUID
    source_id_by_label: dict[str, str] = field(default_factory=dict)   # filename -> Source uuid (str)
    skipped: list[str] = field(default_factory=list)   # filenames whose ingest failed (skipped loudly)
    doc_usage: dict[str, UsageTotals] = field(default_factory=dict)   # filename -> per-doc LLM usage


def ingest_corpus(*, session: Session, settings: Settings, llm: LLMProvider,
                  corpus_dir: str, brain_name: str = "eval-corpus",
                  reranker_model: str = "",
                  max_attempts: int | None = None,
                  _sleep: Callable[[float], None] = time.sleep) -> CorpusResult:
    """Create a brain, ingest every supported file in `corpus_dir` (auto-commit mode), and
    return a label→source-id map. Caller owns the session/transaction.

    The reranker is PER-BRAIN (`Brain.reranker_model_id`), not a `Settings` field, so the eval
    harness stamps it onto the throwaway brain at creation — that's how `stoa eval --reranker`
    A/Bs rerank-off vs a reranker model. Empty string = no reranker (the default).

    Transient-failure resilience: a RECOVERABLE per-doc failure (a Bedrock blip —
    `ProviderUnavailableError`, throttling, 5xx, connection/timeout) is retried with full-jitter
    backoff rather than skipped, so a transient hiccup during a decisive double-ingest A/B can't
    silently produce different doc sets across arms (which invalidates the comparison). A fatal
    error (auth/config/malformed extraction) skips immediately — retries would only waste minutes
    on a genuinely broken doc. `max_attempts` defaults to `settings.ingest_max_attempts` (the same
    knob the user-facing ingest uses); `_sleep` is injectable so tests run without real delays."""
    attempts_cap = max_attempts if max_attempts is not None else settings.ingest_max_attempts
    model, dim = default_embedder(settings)
    brain = create_brain(session, name=brain_name, description="ephemeral eval corpus",
                          embed_model_id=model, embed_dim=dim,
                          reranker_model_id=reranker_model)
    session.flush()
    storage = get_storage(settings)
    converter = get_converter(settings)
    result = CorpusResult(brain_id=brain.id)
    for path in sorted(Path(corpus_dir).iterdir()):
        if not _is_corpus_file(path):
            continue
        # Per-document SAVEPOINT (mirrors run.py's per-query isolation): ingest() writes
        # directly on this session (it adds the Source row + graph rows, never opens its own
        # transaction), so a mid-pipeline failure (e.g. malformed extraction) would leave a
        # partial write and a failed-txn session that breaks the next file's flush and the
        # final Source query. Scoping each file in a savepoint lets a failed doc roll back
        # ONLY its own partial writes — the brain + already-ingested docs survive, and the
        # session stays usable. For the EVAL harness one bad doc must not sink the run: skip
        # it loudly, record it, and continue (the real user-facing ingest path is already
        # per-doc isolated via the ingest_jobs/run_with_retry job model).
        #
        # Bounded RETRY on transient failure: a Bedrock blip mid-ingest is
        # RECOVERABLE (`is_recoverable`) and must be retried, not skipped — otherwise a decisive
        # double-ingest A/B can end up with different doc sets across arms and the comparison is
        # (correctly) flagged invalid. Each attempt takes a FRESH savepoint (a rolled-back one
        # can't be reused); we back off with full jitter between tries and only skip after
        # exhausting `attempts_cap` (or immediately on a fatal error).
        for attempt in range(1, attempts_cap + 1):
            sp = session.begin_nested()
            try:
                # meter this doc's LLM usage (describe/contextualize/extract/reconcile) so
                # the eval report can show per-document ingest cost. Recorded only on success.
                with usage_capture() as _doc_meter:
                    ingest(session=session, settings=settings, storage=storage, converter=converter,
                           llm=llm, brain_id=brain.id, filename=path.name, raw_bytes=path.read_bytes(),
                           context_note="", denoise=False, mode="auto")
                    session.flush()
                sp.commit()
                # commit BEFORE recording usage (preserve ordering) — the doc is now durable.
                result.doc_usage[path.name] = _doc_meter.totals()
                break   # success — stop retrying, move to the next file
            except Exception as exc:   # one doc's failure must not abort the eval batch
                sp.rollback()   # discard this attempt's partial writes; savepoint is spent
                if is_recoverable(exc) and attempt < attempts_cap:
                    _sleep(backoff_delay(attempt - 1, base=settings.ingest_retry_backoff_base,
                                         cap=settings.ingest_retry_backoff_cap))
                    print(f"  ~ eval corpus: retry {attempt}/{attempts_cap} for {path.name}: {exc}")
                    continue   # retry the SAME doc with a fresh savepoint
                reason = ("exhausted retries" if is_recoverable(exc) else "fatal")
                result.skipped.append(path.name)
                print(f"  ! eval corpus: skipped {path.name} ({reason}): {exc}")
                break   # give up on this doc; the next file proceeds
    for src in session.query(Source).filter_by(brain_id=brain.id).all():
        result.source_id_by_label[src.title] = str(src.id)
    return result


def teardown_brain(session: Session, brain_id: uuid.UUID) -> None:
    """Delete the throwaway brain; FK ON DELETE CASCADE removes its sources/chunks/nodes/etc."""
    brain = session.get(Brain, brain_id)
    if brain is not None:
        session.delete(brain)
