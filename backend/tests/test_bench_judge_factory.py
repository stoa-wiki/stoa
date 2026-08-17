"""Tests for the different-family judge factory (stoa.eval.bench.judge_factory).

The benchmark's answerer is a Claude model, so its judge MUST be a different family
(Amazon Nova) to defeat LLM-judge self-preference bias. These tests prove build_judge
re-points a provider's CHAT tier at the judge model, without any network call — a real
LiteLLMProvider is constructed and only its .inference_model_id is inspected (never
dispatched). A gated real-provider test exercises the seam through get_llm and is skipped
unless RUN_EVAL=1.
"""
from __future__ import annotations

import subprocess
import sys

import pytest

from stoa.eval.judge import Judge
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task
from stoa.eval.bench.judge_factory import build_judge

# A Claude-family answerer chat model (what the benchmark answers with) and an
# Amazon-Nova judge model (a DIFFERENT family) — litellm/Bedrock id format, mirroring
# the Titan/Nova "bedrock/amazon.*-v1:0" convention in stoa.providers.models.DEFAULTS.
_ANSWERER_CHAT = "bedrock/us.anthropic.claude-opus-4-8"
_JUDGE_MODEL = "bedrock/amazon.nova-premier-v1:0"


def _answerer_provider(chat_model: str = _ANSWERER_CHAT) -> LiteLLMProvider:
    """A real (but un-invoked) provider bound to a Claude chat model. Construction is
    network-free; only .inference_model_id is read. FakeLLM is deliberately NOT used here:
    its default with_task_overrides/for_task return self (single-model), so it can't reflect
    the re-point — LiteLLMProvider is the seam under test."""
    cfg = ModelConfig(models={task: chat_model for task in Task})
    return LiteLLMProvider(cfg, task=Task.CHAT)


class _SpyProvider:
    """Duck-typed provider that records the override seam calls build_judge makes, so the
    wiring (the exact {Task.CHAT: judge_model} dict and the for_task(Task.CHAT) rebind) is
    asserted directly. with_task_overrides returns self (re-pointed) so both calls land on
    one inspectable object."""

    def __init__(self) -> None:
        self._model_id = "answerer-model"
        self.override_args: dict | None = None
        self.for_task_args = None

    @property
    def inference_model_id(self) -> str:
        return self._model_id

    def with_task_overrides(self, overrides: dict) -> "_SpyProvider":
        self.override_args = overrides
        self._model_id = overrides[Task.CHAT]  # reflect the re-point
        return self

    def for_task(self, task) -> "_SpyProvider":
        self.for_task_args = task
        return self

    def complete(self, prompt: str) -> str:  # pragma: no cover — never invoked in tests
        return "{}"


def test_build_judge_returns_judge_instance(tmp_path):
    judge = build_judge(_answerer_provider(), str(tmp_path), judge_model=_JUDGE_MODEL)
    assert isinstance(judge, Judge)


def test_judge_provider_repointed_to_judge_model(tmp_path):
    """The Judge's underlying provider grades with judge_model — distinct from the Claude
    answerer's chat model. Also asserts judge._model (the cache-key model id derived via
    getattr(llm, 'inference_model_id')) reflects the judge model, not the answerer's."""
    judge = build_judge(_answerer_provider(), str(tmp_path), judge_model=_JUDGE_MODEL)
    assert judge._llm.inference_model_id == _JUDGE_MODEL
    assert judge._llm.inference_model_id != _ANSWERER_CHAT
    assert judge._model == _JUDGE_MODEL


def test_answerer_provider_not_mutated(tmp_path):
    """build_judge re-points a COPY (the seam is immutable) — the caller's answerer provider
    must still report its own Claude chat model, so the answerer keeps answering as Claude."""
    answerer = _answerer_provider()
    build_judge(answerer, str(tmp_path), judge_model=_JUDGE_MODEL)
    assert answerer.inference_model_id == _ANSWERER_CHAT


def test_build_judge_calls_override_seam_with_chat_and_judge_model(tmp_path):
    """Wiring: build_judge overrides ONLY the CHAT tier with judge_model, then binds the
    returned provider to Task.CHAT so its .complete() runs on the judge model."""
    spy = _SpyProvider()
    build_judge(spy, str(tmp_path), judge_model=_JUDGE_MODEL)
    assert spy.override_args == {Task.CHAT: _JUDGE_MODEL}
    assert spy.for_task_args is Task.CHAT


def test_build_judge_does_not_import_retrieval_or_ingest():
    """Importing the factory must not drag in the retrieval/ingest engine — it's a thin
    seam over Judge + the provider override API. Checked in a fresh interpreter so a
    sibling test's imports can't mask a real dependency leak."""
    code = (
        "import sys\n"
        "from stoa.eval.bench.judge_factory import build_judge\n"
        "leaked = sorted(m for m in sys.modules "
        "if m.startswith('stoa.retrieval') or m.startswith('stoa.ingest'))\n"
        "assert not leaked, leaked\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, (result.stdout + result.stderr)


@pytest.mark.eval
def test_build_judge_real_provider(require_eval, tmp_path):
    """Real-provider wiring (skipped unless RUN_EVAL=1): the registry-built provider's
    override seam re-points a live provider at the Nova judge model. No dispatch — only
    .inference_model_id is inspected — so it stays credential-light, but it proves the seam
    on the actual get_llm() provider, not just a hand-built ModelConfig."""
    from stoa.config import Settings
    from stoa.providers.llm import get_llm

    llm = get_llm(Settings())
    judge = build_judge(llm, str(tmp_path), judge_model=_JUDGE_MODEL)
    assert isinstance(judge, Judge)
    assert judge._llm.inference_model_id == _JUDGE_MODEL
    assert judge._model == _JUDGE_MODEL
