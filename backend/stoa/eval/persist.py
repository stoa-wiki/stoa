"""The reusable-brain manifest: a sidecar JSON inside the gitignored
`.eval_cache/` (beside the judge verdict cache) mapping a fingerprint → the persisted brain it
built. Eval-only state stays in eval-only files — NO product-schema column.

Resilience mirrors the judge cache: a corrupt/unreadable manifest is a miss (never a crash);
writes are atomic (temp + os.replace). lookup re-verifies the brain row still exists in Postgres,
so a wiped/migrated DB can never cause a stale-brain reuse — the dangling entry is pruned."""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from stoa.models import Brain

_MANIFEST = "brains.json"


def _path(cache_dir: str) -> Path:
    return Path(cache_dir) / _MANIFEST


def _read(cache_dir: str) -> dict:
    """The whole manifest as a dict; {} on missing/corrupt/unreadable (self-healing, like the judge cache)."""
    p = _path(cache_dir)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError, ValueError):
        return {}


def _write(cache_dir: str, data: dict) -> None:
    """Atomic write: temp file in the same dir then os.replace. Best-effort — a write failure
    must not break the eval run (the brain is rebuilt next time at worst)."""
    d = Path(cache_dir)
    d.mkdir(parents=True, exist_ok=True)
    target = _path(cache_dir)
    tmp = target.with_suffix(target.suffix + f".tmp.{os.getpid()}")
    try:
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
        os.replace(tmp, target)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def record_brain(cache_dir: str, fingerprint: str, brain_id: uuid.UUID, components: dict) -> None:
    data = _read(cache_dir)
    data[fingerprint] = {"brain_id": str(brain_id), "components": components}
    _write(cache_dir, data)


def all_entries(cache_dir: str) -> dict:
    """The whole manifest (fingerprint → entry). For diagnostics (stale-reason reporting)."""
    return _read(cache_dir)


def forget_brain(cache_dir: str, fingerprint: str) -> None:
    data = _read(cache_dir)
    if fingerprint in data:
        del data[fingerprint]
        _write(cache_dir, data)


def lookup_brain(session, cache_dir: str, fingerprint: str) -> uuid.UUID | None:
    """Return the persisted brain id for this fingerprint IFF it's recorded, its brain_id is a
    valid UUID, AND (when a session is given) the brain row still exists in Postgres.

    Pruning is deliberate and conservative — we only DELETE an entry we've positively shown to be
    invalid: a malformed brain_id, or a real session that finds no matching row (a wiped/migrated
    DB → never a stale reuse). When `session is None` we simply CANNOT verify, so we return None
    WITHOUT pruning (don't destroy state we couldn't check — the fast unit path passes None against
    an empty manifest, and a real run always passes a session)."""
    entry = _read(cache_dir).get(fingerprint)
    if not entry:
        return None
    try:
        bid = uuid.UUID(entry["brain_id"])
    except (KeyError, ValueError):          # malformed entry: positively invalid → prune
        forget_brain(cache_dir, fingerprint)
        return None
    if session is None:                     # cannot verify → miss, but do NOT prune
        return None
    if session.get(Brain, bid) is None:     # verified absent (DB wiped/migrated) → prune
        forget_brain(cache_dir, fingerprint)
        return None
    return bid
