"""The MCP-eval staleness guard: a fingerprint over everything that could change the ANSWER a
gold query gets when routed THROUGH the MCP tools — so the full-corpus real-Bedrock MCP eval
(tests/test_mcp_eval.py) self-skips when nothing relevant moved, and re-runs (naming what moved)
when it did.

What can change a tool's answer, and is therefore folded into the fingerprint:
  1. The corpus + the ingestion identity — the EXISTING `compute_ingest_fingerprint` digest
     (corpus bytes + all of stoa/ingest/**.py + the ingest-time model ids + chunk/flags). A
     corpus or ingestion change rebuilds the graph → different answers, exactly as the ingest
     fingerprint already captures for --reuse-brain.
  2. The MCP tool surface — every .py under stoa/mcp/. `stoa_ask` runs through the auth adapter →
     resolve_brain → ask_tool; a change to any of that (e.g. how citations are shaped, how a brain
     is resolved) can alter what the caller sees, so a tool-code edit must re-run the eval.
  3. The retrieval code the tools reach — every .py under stoa/retrieval/. `ask_tool` wraps
     `answer()` (retrieve + synthesize), so a seed/fusion/rerank/graph-walk/synthesis change moves
     the answers even with an identical graph. This is DELIBERATELY hashed here (unlike the ingest
     fingerprint, which excludes retrieval on purpose — retrieval is what an A/B *varies* against a
     frozen brain). For the MCP eval the whole path is under test, so retrieval IS in scope.
  4. The CHAT (synthesis) model id — `answer()` writes the actual answer TEXT via
     `llm.for_task(Task.CHAT)` (pipeline.py). The ingest fingerprint rightly OMITS chat (it never
     touches the graph), but this eval's whole point is the through-the-tool ANSWER, so swapping
     STOA_MODEL_CHAT changes the answer while leaving EXTRACT/RECONCILE unchanged — it must move the
     digest here or a stale PASS would false-skip a real answer change.
  5. The retrieval-time Settings VALUES `retrieve()` reads — hashing the retrieval CODE isn't enough,
     because these knobs are STOA_-env-overridable (the code comments explicitly invite A/B-ing them
     via env) and each changes which chunks/graph nodes reach synthesis → a different answer with the
     code unchanged. Mirrors the ingest fingerprint's "hash the code AND capture the env/flag params"
     pattern (ingest_code + chunk_target_tokens/content_aware_extraction). Only the fields `retrieve()`
     + the gate/PPR/walk it calls actually consume are folded in (verified against pipeline.py/gate.py/
     walk.py), not every Settings field: seed_k, candidate_k, hybrid, gate + its agreement knobs, ppr,
     graph_depth, ppr_max_nodes, context_budget_tokens. (The reranker is per-BRAIN, snapshotted at
     brain creation → already covered by the brain identity, so it's not a retrieve-time Settings read.)

The result cache (mcp_eval.json) mirrors persist.py's atomic-JSON, self-healing pattern: a
corrupt/missing manifest is a MISS (→ run), never a crash; writes are atomic (temp + os.replace).
It's a SEPARATE sidecar from the brains.json brain-reuse manifest — this records fingerprint→PASS
result summaries, orthogonal to the brain-cache reuse the eval also leans on for the 25-min ingest.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from stoa.eval.fingerprint import Fingerprint, compute_ingest_fingerprint

# The two code trees the MCP eval's answer path depends on, beyond ingestion. Kept as a name→dir
# map so the hashing helper is generic + unit-testable against a tmp dir (no need to edit the real
# packages to prove a code edit moves the digest).
_MCP_DIR = Path(__file__).resolve().parent.parent / "mcp"
_RETRIEVAL_DIR = Path(__file__).resolve().parent.parent / "retrieval"


def _hash_py_tree(root: Path) -> str:
    """Hash every .py under `root` (sorted by relative path; path + bytes) — mirrors
    fingerprint._hash_ingest_code's "hash the whole package, not a curated subset" choice, the
    maximally-safe option: any edit anywhere in the tree re-hashes and re-runs the eval. A missing
    dir hashes to the empty-tree digest (stable), so the function never raises."""
    h = hashlib.sha256()
    if root.is_dir():
        for path in sorted(root.rglob("*.py"), key=lambda p: str(p.relative_to(root))):
            h.update(str(path.relative_to(root)).encode())
            h.update(b"\0")
            h.update(path.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def compute_mcp_eval_fingerprint(corpus_dir: str, *, llm_provider: str,
                                 describe_model_id: str, extract_model_id: str,
                                 reconcile_model_id: str, embed_model_id: str,
                                 chat_model_id: str,
                                 chunk_target_tokens: int = 512,
                                 chunk_overlap_tokens: int = 64,
                                 contextual_enabled: bool = True,
                                 content_aware_extraction: bool = False,
                                 retrieval_settings: dict | None = None) -> Fingerprint:
    """Fingerprint over everything that could change a gold query's answer THROUGH the MCP tools.

    Composes the EXISTING ingest fingerprint (so a corpus/ingestion/model change re-runs exactly as
    the brain-cache reuse already handles it) with the MCP tool-surface hash, the retrieval-code
    hash (because `stoa_ask` → `answer()` reaches both), the CHAT (synthesis) model id, and the
    retrieval-time Settings VALUES `retrieve()` reads. The `components` dict carries the ingest
    components PLUS `mcp_code`, `retrieval_code`, `chat_model_id`, and one `retrieval:<field>` entry
    per retrieval knob, so `diff_components` (fingerprint.py) can name which layer moved on a re-run
    — the eval never re-runs silently.

    `content_aware_extraction` defaults to False to match Settings.content_aware_extraction (config.py);
    the live path always passes the real settings value, so the default only matters for a bare call.

    `retrieval_settings` is the dict of retrieval-time knobs to fold in. Pass exactly the fields
    `retrieve()` + the gate/PPR/walk it calls consume (see the module docstring); unknown keys are
    still hashed (forward-safe), and a None/missing dict folds in nothing (a bare call is stable)."""
    ingest = compute_ingest_fingerprint(
        corpus_dir, llm_provider=llm_provider,
        describe_model_id=describe_model_id, extract_model_id=extract_model_id,
        reconcile_model_id=reconcile_model_id, embed_model_id=embed_model_id,
        chunk_target_tokens=chunk_target_tokens, chunk_overlap_tokens=chunk_overlap_tokens,
        contextual_enabled=contextual_enabled, content_aware_extraction=content_aware_extraction)
    components = dict(ingest.components)   # copy — don't mutate the ingest fingerprint's dict
    components["mcp_code"] = _hash_py_tree(_MCP_DIR)
    components["retrieval_code"] = _hash_py_tree(_RETRIEVAL_DIR)
    components["chat_model_id"] = chat_model_id
    # Namespace the retrieval-time knobs under `retrieval:<field>` so each is a distinct, nameable
    # component (diff_components points at the exact one that moved) and they can't collide with an
    # ingest key. Sorted for a stable digest regardless of dict ordering.
    for field, value in sorted((retrieval_settings or {}).items()):
        components[f"retrieval:{field}"] = value
    composite = hashlib.sha256(
        json.dumps(components, sort_keys=True).encode()
    ).hexdigest()
    return Fingerprint(digest=composite, components=components)


# --------------------------------------------------------------------------------------------------
# The MCP-eval RESULT cache: a small sidecar JSON (mcp_eval.json) mapping fingerprint → last result.
# Same atomic-write + self-healing shape as persist.py, but a SEPARATE manifest (result summaries,
# not brain ids). A recorded PASS for the current fingerprint → the eval self-skips.
# --------------------------------------------------------------------------------------------------

_MANIFEST = "mcp_eval.json"


def _manifest_path(cache_dir: str) -> Path:
    return Path(cache_dir) / _MANIFEST


def _read_results(cache_dir: str) -> dict:
    """The whole result manifest as a dict; {} on missing/corrupt/unreadable (self-healing, like
    the brain manifest + judge cache). A miss/corruption must never crash the eval — it just means
    'no record' → run."""
    p = _manifest_path(cache_dir)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError, ValueError):
        return {}


def _write_results(cache_dir: str, data: dict) -> None:
    """Atomic write: temp file in the same dir then os.replace. Best-effort — a write failure must
    not break the eval run (the result is simply re-derived next time)."""
    d = Path(cache_dir)
    d.mkdir(parents=True, exist_ok=True)
    target = _manifest_path(cache_dir)
    tmp = target.with_suffix(target.suffix + f".tmp.{os.getpid()}")
    try:
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True))
        os.replace(tmp, target)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def record_result(cache_dir: str, fingerprint: str, *, result: str,
                  components: dict, summary: dict | None = None) -> None:
    """Record this fingerprint's outcome. `result` is "PASS"/"FAIL"; `components` lets a later run
    name what moved (diff_components); `summary` is an optional human-readable result blob (metrics)."""
    data = _read_results(cache_dir)
    data[fingerprint] = {"result": result, "components": components,
                         "summary": summary or {}}
    _write_results(cache_dir, data)


def should_skip(cache_dir: str, fingerprint: str) -> bool:
    """True IFF this exact fingerprint is recorded with result == "PASS" → the tool surface +
    retrieval + corpus are unchanged since a passing run, so the eval can self-skip. A missing
    entry, a corrupt manifest, or a recorded FAIL all return False (→ run) — we only skip on a
    positively-recorded PASS (never skip into an unknown/failed state)."""
    entry = _read_results(cache_dir).get(fingerprint)
    return bool(entry) and entry.get("result") == "PASS"


def all_results(cache_dir: str) -> dict:
    """The whole result manifest (fingerprint → entry). For diagnostics (stale-reason reporting)."""
    return _read_results(cache_dir)
