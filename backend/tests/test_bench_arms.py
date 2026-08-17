"""Tests for the ARMS / baselines of the honest eval benchmark (``stoa/eval/bench/arms.py``).

Strict-TDD, additive-only. These lock:
  * the two Settings arms — ``naive_settings`` (plain-vector single-shot floor) and
    ``stoa_settings`` (full-engine) — as pure COPIES that never mutate their input, and
  * ``closed_book_answer`` — synthesize from prior knowledge with NO retrieved context, metering
    tokens through the shared eval capture seam.

They also enforce the module's headline invariant: ``arms.py`` is PROVABLY independent of the
retrieval/ingest engine — it imports nothing from ``stoa.retrieval`` / ``stoa.ingest``, statically
(AST of its own import lines) and at runtime (a fresh interpreter never pulls the engine into
``sys.modules`` just by importing this module).
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

from stoa.config import Settings
from stoa.eval.bench.arms import closed_book_answer, naive_settings, stoa_settings
from stoa.eval.usage import UsageTotals
from stoa.providers.llm import FakeLLM
from stoa.providers.models import Task

_ARMS_PATH = Path(__file__).resolve().parents[1] / "stoa" / "eval" / "bench" / "arms.py"


def _all_on() -> Settings:
    """A Settings with every retrieval enhancement explicitly ON (env-independent: init kwargs
    outrank any ambient STOA_* env / .env, so these tests don't depend on the process env)."""
    return Settings(retrieval_hybrid=True, retrieval_ppr=True, retrieval_gate=True,
                    retrieval_seed_vector=True, retrieval_graph_depth=1)


def _all_off() -> Settings:
    """A Settings with every retrieval enhancement explicitly OFF (env-independent, see _all_on)."""
    return Settings(retrieval_hybrid=False, retrieval_ppr=False, retrieval_gate=False,
                    retrieval_seed_vector=False, retrieval_graph_depth=0)


# --- naive_settings: the plain-vector single-shot baseline -------------------------------------

def test_naive_settings_turns_every_retrieval_enhancement_off():
    out = naive_settings(_all_on())
    assert out.retrieval_hybrid is False
    assert out.retrieval_ppr is False
    assert out.retrieval_gate is False
    assert out.retrieval_seed_vector is False
    assert out.retrieval_graph_depth == 0


def test_naive_settings_does_not_mutate_input():
    s = _all_on()
    naive_settings(s)  # returns a copy; the input must be untouched
    assert s.retrieval_hybrid is True
    assert s.retrieval_ppr is True
    assert s.retrieval_gate is True
    assert s.retrieval_seed_vector is True
    assert s.retrieval_graph_depth == 1


# --- stoa_settings: the full-engine arm --------------------------------------------------------

def test_stoa_settings_turns_every_retrieval_enhancement_on():
    out = stoa_settings(_all_off())
    assert out.retrieval_hybrid is True
    assert out.retrieval_ppr is True
    assert out.retrieval_gate is True
    assert out.retrieval_seed_vector is True
    assert out.retrieval_graph_depth == 1


def test_stoa_settings_does_not_mutate_input():
    s = _all_off()
    stoa_settings(s)  # returns a copy; the input must be untouched
    assert s.retrieval_hybrid is False
    assert s.retrieval_ppr is False
    assert s.retrieval_gate is False
    assert s.retrieval_seed_vector is False
    assert s.retrieval_graph_depth == 0


def test_stoa_settings_preserves_unrelated_fields():
    # It's a COPY of the passed Settings, not a reconstruct-from-defaults — unrelated fields ride
    # through unchanged so an arm inherits the caller's provider/db/etc. config.
    s = _all_off().model_copy(update={"database_url": "postgresql+psycopg://x:y@z/db"})
    out = stoa_settings(s)
    assert out.database_url == "postgresql+psycopg://x:y@z/db"


# --- closed_book_answer: no-retrieval, prior-knowledge answer ----------------------------------

def test_closed_book_answer_returns_scripted_answer_and_meters_output():
    llm = FakeLLM(responses=["Paris is the capital."])
    answer, totals = closed_book_answer(llm=llm, question="What is the capital of France?")
    assert answer == "Paris is the capital."
    assert isinstance(totals, UsageTotals)
    # FakeLLM meters nothing at the provider boundary; the closed-book answerer counts the produced
    # answer deterministically (like run.py's synthesis-output count), so output is metered anyway.
    assert totals.output_tokens > 0


def test_closed_book_answer_uses_chat_tier_and_only_the_question():
    """The answer is produced on the CHAT tier from a prompt carrying ONLY the question (plus a
    short instruction) — never a retrieved-context block (the function has no context parameter)."""
    seen: dict = {}

    class _RecordingLLM(FakeLLM):
        def for_task(self, task):
            seen["task"] = task
            return self

        def complete(self, prompt):
            seen["prompt"] = prompt
            return super().complete(prompt)

    llm = _RecordingLLM(responses=["Alexander Fleming."])
    answer, _ = closed_book_answer(llm=llm, question="Who discovered penicillin?")
    assert answer == "Alexander Fleming."
    assert seen["task"] is Task.CHAT
    assert "Who discovered penicillin?" in seen["prompt"]


# --- the headline invariant: engine independence -----------------------------------------------

def test_arms_module_imports_nothing_from_retrieval_or_ingest():
    """Static proof: parse arms.py's OWN import statements — none may reference the engine."""
    tree = ast.parse(_ARMS_PATH.read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    offenders = {
        m for m in imported
        if m in ("stoa.retrieval", "stoa.ingest")
        or m.startswith("stoa.retrieval.") or m.startswith("stoa.ingest.")
    }
    assert not offenders, f"arms.py must not import the engine, but imports: {sorted(offenders)}"


def test_importing_arms_does_not_pull_the_engine_into_sys_modules():
    """Runtime proof: in a FRESH interpreter, importing the module must not (transitively) load any
    stoa.retrieval / stoa.ingest submodule — the benchmark's baselines stay decoupled from the very
    engine they neutrally measure. Run in a subprocess so the pytest session's own imports (which
    have already loaded the engine) can't mask a real coupling."""
    code = (
        "import sys\n"
        "import stoa.eval.bench.arms\n"  # noqa: F401 — importing for its side effect on sys.modules
        "bad = sorted(m for m in sys.modules if m in ('stoa.retrieval', 'stoa.ingest')\n"
        "             or m.startswith('stoa.retrieval.') or m.startswith('stoa.ingest.'))\n"
        "assert not bad, bad\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, f"engine leaked into sys.modules.\nstdout={r.stdout!r}\nstderr={r.stderr!r}"
