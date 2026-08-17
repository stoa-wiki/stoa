import math

from stoa.eval.judge import Judge, JudgeVerdict


class _StubLLM:
    """Returns a scripted JSON verdict regardless of prompt; records call count."""
    def __init__(self, payload: str):
        self.payload = payload
        self.calls = 0

    def complete(self, prompt: str) -> str:
        self.calls += 1
        return self.payload


class _RaisingLLM:
    """Simulates a transient provider failure (e.g. Bedrock 429) on every call."""
    def __init__(self, exc: Exception):
        self.exc = exc
        self.calls = 0

    def complete(self, prompt: str) -> str:
        self.calls += 1
        raise self.exc


def test_judge_coverage_counts_present_points(tmp_path):
    stub = _StubLLM('{"covered": [true, false]}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.answer_coverage(question="q", answer="Alice joined in 2020",
                          expected_points=["Alice joined in 2020", "She left in 2022"])
    assert isinstance(v, JudgeVerdict)
    assert v.score == 0.5            # 1 of 2 points covered
    assert v.detail["covered"] == [True, False]


def test_judge_faithfulness_binary(tmp_path):
    stub = _StubLLM('{"supported": true}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.faithfulness(answer="Alice joined in 2020", context="Alice joined Acme in 2020")
    assert v.score == 1.0


def test_judge_caches_by_inputs_and_prompt_version(tmp_path):
    stub = _StubLLM('{"supported": true}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    j.faithfulness(answer="a", context="c")
    j.faithfulness(answer="a", context="c")   # identical inputs → cache hit, no second call
    assert stub.calls == 1


def test_judge_averages_n_runs(tmp_path):
    # n_runs=3 with a stub that always says supported → 1.0; assert it called 3x (pre-cache key includes run idx)
    stub = _StubLLM('{"supported": true}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=3)
    v = j.faithfulness(answer="x", context="y")
    assert v.score == 1.0
    assert stub.calls == 3


def test_judge_parse_failure_scores_nan_not_zero(tmp_path):
    # An unparseable response is "unmeasurable" → NaN (NOT a hard 0.0 failure) and must
    # NOT be cached, so a transient bad response gets a fresh attempt on the next run.
    stub = _StubLLM("I cannot answer that.")
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.faithfulness(answer="a", context="c")
    assert math.isnan(v.score)
    # No cache file written for an unparseable verdict.
    assert list(tmp_path.glob("*.json")) == []
    # And because nothing was cached, a re-run still calls the provider.
    j.faithfulness(answer="a", context="c")
    assert stub.calls == 2


def test_judge_provider_error_yields_nan_no_crash(tmp_path):
    # A transient provider exception (e.g. Bedrock 429/timeout) must not crash the run;
    # the run becomes NaN and is not cached.
    stub = _RaisingLLM(RuntimeError("429"))
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.faithfulness(answer="a", context="c")
    assert isinstance(v, JudgeVerdict)
    assert math.isnan(v.score)
    assert list(tmp_path.glob("*.json")) == []


def test_judge_corrupt_cache_recovers(tmp_path):
    # A corrupt/truncated cache file must self-heal: treat as a MISS and recompute,
    # not crash.
    stub = _StubLLM('{"supported": true}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    cache_path = j._key("faithfulness", "c||a", 0)
    cache_path.write_text("{not valid json")
    v = j.faithfulness(answer="a", context="c")
    assert stub.calls == 1          # recomputed despite the garbage file
    assert v.score == 1.0


def test_judge_empty_points_is_nan(tmp_path):
    stub = _StubLLM('{"covered": []}')
    j = Judge(llm=stub, cache_dir=str(tmp_path), n_runs=1)
    v = j.answer_coverage(question="q", answer="a", expected_points=[])
    assert math.isnan(v.score)


def test_judge_coverage_pads_and_truncates(tmp_path):
    # Too few booleans → padded False; too many → truncated to the number of points.
    short = _StubLLM('{"covered": [true]}')
    j1 = Judge(llm=short, cache_dir=str(tmp_path / "short"), n_runs=1)
    v1 = j1.answer_coverage(question="q", answer="a", expected_points=["p1", "p2"])
    assert v1.score == 0.5          # second point padded False
    assert v1.detail["covered"] == [True, False]

    long = _StubLLM('{"covered": [true, true, true]}')
    j2 = Judge(llm=long, cache_dir=str(tmp_path / "long"), n_runs=1)
    v2 = j2.answer_coverage(question="q", answer="a", expected_points=["p1", "p2"])
    assert v2.score == 1.0          # truncated to 2 points
    assert v2.detail["covered"] == [True, True]
