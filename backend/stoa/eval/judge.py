"""A thin, owned LLM-judge: binary faithfulness + answer-point coverage. Strong model,
temperature 0 (caller configures the provider), N-averaged, with an on-disk verdict cache
keyed on (inputs_hash, model, prompt_version). Owned rather than RAGAS
(Hamel/Eugene Yan; RAGAS NaN/version-churn). The judge LLM must be a real provider at run
time; tests inject a stub."""
from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

PROMPT_VERSION = "v1"   # bump to intentionally invalidate the cache when prompts change


class _Completable(Protocol):
    def complete(self, prompt: str) -> str: ...


@dataclass
class JudgeVerdict:
    score: float                       # 0..1, or math.nan when unmeasurable
    detail: dict = field(default_factory=dict)


# NOTE: the {{ }} around the JSON examples are load-bearing — str.format() consumes a single
# pass of {…} placeholders, so the doubled braces emit literal { } and a brace appearing in
# the substituted answer/context content is NOT re-interpreted as a placeholder (no
# brace-injection crash). Keep them doubled and substitute only via .format(); don't switch
# to f-strings or %-formatting over user content.
_FAITHFULNESS_PROMPT = (
    "You are a strict evaluator. Decide whether the ANSWER is fully supported by the CONTEXT "
    "(no claims that the context does not entail). Reply with ONLY compact JSON: "
    '{{"supported": true|false}}.\n\nCONTEXT:\n{context}\n\nANSWER:\n{answer}\n')

_COVERAGE_PROMPT = (
    "You are a strict evaluator. For each EXPECTED POINT, decide whether the ANSWER contains "
    "that fact. Reply with ONLY compact JSON: {{\"covered\": [true|false, ...]}} with one "
    "boolean per point, in order.\n\nQUESTION:\n{question}\n\nANSWER:\n{answer}\n\n"
    "EXPECTED POINTS:\n{points}\n")

_RELEVANCY_PROMPT = (
    "Given an ANSWER, generate {n} different questions that the answer would directly and "
    "completely answer. Also decide whether the answer is noncommittal (evasive, or says it "
    "lacks information). Reply with ONLY compact JSON: "
    '{{"questions": ["...", ...], "noncommittal": true|false}}.\n\nANSWER:\n{answer}\n')


def _mean_or_nan(values: list[float]) -> float:
    """Mean of the non-NaN values; NaN if there are none. Mirrors the run orchestrator's
    aggregation so an unmeasurable run never silently counts as a hard 0.0."""
    valid = [v for v in values if not math.isnan(v)]
    return sum(valid) / len(valid) if valid else math.nan


class Judge:
    """Faithfulness + answer-coverage LLM-judge.

    n_runs (>=1) self-consistency sampling: N>1 only reduces variance when the *caller*
    configures the provider with temperature>0 (independent samples). At temperature 0 the
    runs are deterministic, so N>1 buys nothing but cost — keep N=1 there. Re-runs are free
    regardless of temperature because well-formed verdicts are cached per (inputs, model,
    prompt_version, run_idx); run_idx stays in the cache key precisely so temp>0 sampling
    caches each independent draw. Prefer an ODD n_runs: coverage uses per-point majority vote,
    and an even N biases ties toward True (votes*2 >= N counts a tie as covered)."""

    def __init__(self, llm: _Completable, cache_dir: str, n_runs: int = 3):
        self._llm = llm
        self._model = getattr(llm, "inference_model_id", "unknown")
        self._n = max(1, n_runs)
        self._cache = Path(cache_dir)
        self._cache.mkdir(parents=True, exist_ok=True)

    def _key(self, kind: str, payload: str, run_idx: int) -> Path:
        h = hashlib.sha256(
            f"{kind}|{self._model}|{PROMPT_VERSION}|{run_idx}|{payload}".encode()).hexdigest()
        return self._cache / f"{kind}-{h}.json"

    def _ask_json(self, kind: str, prompt: str, payload: str, run_idx: int,
                  required_key: str) -> dict | None:
        """Return a well-formed verdict dict, or None when the run is unmeasurable (provider
        error, unparseable response, or a parsed object missing `required_key`). Only
        well-formed verdicts are cached — a transient bad response gets a fresh attempt next
        run. The cache is self-healing: a corrupt/truncated file is treated as a miss."""
        cache_path = self._key(kind, payload, run_idx)
        if cache_path.exists():
            try:
                return json.loads(cache_path.read_text())
            except (json.JSONDecodeError, OSError, ValueError):
                # Corrupt/truncated/unreadable cache file → treat as a MISS and recompute.
                pass
        try:
            raw = self._llm.complete(prompt).strip()
        except Exception:  # provider error (e.g. Bedrock 429/timeout): unmeasurable, no crash
            # Return None so the caller maps this run to NaN (never a hard 0.0) and nothing is
            # cached — a transient failure gets a fresh attempt on the next run.
            return None
        verdict = _parse_json(raw)
        if verdict is None or required_key not in verdict:
            # Unparseable or missing the expected key → unmeasurable; do NOT cache.
            return None
        self._write_cache(cache_path, verdict)
        return verdict

    @staticmethod
    def _write_cache(cache_path: Path, verdict: dict) -> None:
        """Atomic write: serialize to a temp file in the same dir, then os.replace() so an
        interrupted write can never leave a half-written (corrupt) cache file behind."""
        tmp = cache_path.with_suffix(cache_path.suffix + f".tmp.{os.getpid()}")
        try:
            tmp.write_text(json.dumps(verdict))
            os.replace(tmp, cache_path)
        except OSError:
            # Best-effort cache; a write failure must not break the eval run.
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def faithfulness(self, *, answer: str, context: str) -> JudgeVerdict:
        prompt = _FAITHFULNESS_PROMPT.format(context=context, answer=answer)
        scores: list[float] = []
        for i in range(self._n):
            v = self._ask_json("faithfulness", prompt, f"{context}||{answer}", i,
                                required_key="supported")
            if v is None:
                scores.append(math.nan)          # unmeasurable run (parse/provider failure)
            else:
                scores.append(1.0 if v.get("supported") is True else 0.0)
        return JudgeVerdict(score=_mean_or_nan(scores), detail={"runs": scores})

    def answer_coverage(self, *, question: str, answer: str,
                        expected_points: list[str]) -> JudgeVerdict:
        if not expected_points:
            return JudgeVerdict(score=math.nan, detail={"covered": []})
        points_block = "\n".join(f"- {p}" for p in expected_points)
        prompt = _COVERAGE_PROMPT.format(question=question, answer=answer, points=points_block)
        # Per-point majority vote across runs. This intentionally differs from faithfulness's
        # mean-of-runs: coverage scores each point as a binary (majority of runs say covered),
        # then means across points — a per-point consensus, not an average of run scores.
        per_point_runs: list[list[bool]] = []
        for i in range(self._n):
            v = self._ask_json("coverage", prompt, f"{question}||{answer}||{points_block}", i,
                                required_key="covered")
            if v is None or not isinstance(v.get("covered"), list):
                continue                         # skip unmeasurable runs (no usable `covered`)
            covered = v["covered"]
            covered = (covered + [False] * len(expected_points))[:len(expected_points)]
            per_point_runs.append([bool(x) for x in covered])
        if not per_point_runs:
            # No run produced a usable `covered` list → unmeasurable.
            return JudgeVerdict(score=math.nan, detail={"covered": []})
        # majority-vote each point across the runs that succeeded
        n_usable = len(per_point_runs)
        final = []
        for j in range(len(expected_points)):
            votes = sum(1 for run in per_point_runs if run[j])
            final.append(votes * 2 >= n_usable)   # majority (tie → covered)
        return JudgeVerdict(score=sum(final) / len(final), detail={"covered": final})

    def answer_relevancy(self, *, question: str, answer: str, embedder,
                         n_questions: int = 3) -> JudgeVerdict:
        """RAGAS response-relevancy, owned impl: LLM reverse-generates n_questions
        from the answer; score = mean cosine(sim(generated_q, original_q)). If the answer is
        flagged noncommittal → 0.0. Fail-open to NaN; well-formed verdicts cached. `embedder`
        is any object with .embed(text) -> list[float] (the eval brain's embedder)."""
        prompt = _RELEVANCY_PROMPT.format(n=n_questions, answer=answer)
        v = self._ask_json("relevancy", prompt, f"{question}||{answer}", 0,
                           required_key="questions")
        if v is None:
            return JudgeVerdict(score=math.nan, detail={})   # unmeasurable (parse/provider)
        if v.get("noncommittal") is True:
            return JudgeVerdict(score=0.0, detail={"noncommittal": True})
        gen_qs = [q for q in (v.get("questions") or []) if isinstance(q, str) and q.strip()]
        if not gen_qs:
            return JudgeVerdict(score=math.nan, detail={"questions": []})
        try:
            q_vec = embedder.embed(question)
            sims = [_cosine(q_vec, embedder.embed(g)) for g in gen_qs]
        except Exception:   # noqa: BLE001 — an embed failure is unmeasurable, not a crash
            return JudgeVerdict(score=math.nan, detail={"embed_error": True})
        # NOTE: cosine ∈ [-1, 1], so an off-intent answer can score < 0. Left unclamped on
        # purpose — this is reported, not gated, and the sign is informative. Don't 0..1-clamp
        # unless a downstream consumer requires it.
        score = sum(sims) / len(sims)
        return JudgeVerdict(score=score, detail={"sims": sims})


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _parse_json(raw: str) -> dict | None:
    """Tolerant JSON extraction (strip code fences / prose around the object). Returns None
    when no valid JSON object can be extracted, so callers can distinguish "unparseable /
    unmeasurable" from a well-formed verdict — an unparseable response must score NaN, not a
    hard 0.0, and must not be cached."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = raw[raw.find("{"):]
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        return json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None
