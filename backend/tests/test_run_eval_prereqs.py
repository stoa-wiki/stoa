"""Unit coverage for the exit-gate RUN_EVAL scaffolding (the harness prereqs the orchestrator's
real-Bedrock run depends on):

  * Feature F `extraction_type_prior` toggle — config default + env override, INGESTION-touching
    registration (so the no-harm A/B rebuilds per arm), fingerprint invalidation, and the BEHAVIORAL
    guarantee that toggling it OFF drops the soft-prior block from the EXTRACT prompt (byte-identical to
    the pre-F prompt → isolates F's recall effect).
  * G1 `seed_vector` CLI wiring — the `stoa eval compare --seed-vector-a/b` flags parse and stay a
    single-ingest McNemar (retrieval-time), plus the `--type-prior-a/b` flags for the F ablation.

These are deterministic (no provider); the real-Bedrock cells live behind RUN_EVAL=1 in
tests/test_run_eval_bedrock.py.
"""
from __future__ import annotations

from stoa.cli import build_parser
from stoa.config import Settings
from stoa.eval.arms import ArmConfig, _INGESTION_TOUCHING, classify_ingest_mode
from stoa.eval.fingerprint import compute_ingest_fingerprint


# ── config toggle ───────────────────────────────────────────────────────────────────────────────────
def test_extraction_type_prior_default_on_and_env_override(monkeypatch):
    assert Settings(_env_file=None).extraction_type_prior is True   # invisible, always-on default
    monkeypatch.setenv("STOA_EXTRACTION_TYPE_PRIOR", "false")
    assert Settings(_env_file=None).extraction_type_prior is False


# ── arms: F is ingestion-touching (double-ingest), G1 seed_vector is retrieval-time (single) ─────────
def test_extraction_type_prior_registered_ingestion_touching():
    assert "extraction_type_prior" in _INGESTION_TOUCHING


def test_extraction_type_prior_diff_forces_double_ingest():
    mode, reason = classify_ingest_mode(
        [ArmConfig(extraction_type_prior=True), ArmConfig(extraction_type_prior=False)])
    assert mode == "double"
    assert "extraction_type_prior" in reason


def test_seed_vector_diff_stays_single_ingest():
    mode, _ = classify_ingest_mode([ArmConfig(seed_vector=True), ArmConfig(seed_vector=False)])
    assert mode == "single"


# ── fingerprint invalidation ─────────────────────────────────────────────────────────────────────────
def _fp(**kw):
    return compute_ingest_fingerprint(
        "eval/corpus_multihop", llm_provider="fake", describe_model_id="d", extract_model_id="e",
        reconcile_model_id="r", embed_model_id="m", **kw)


def test_fingerprint_includes_type_prior_and_flip_invalidates():
    on, off = _fp(extraction_type_prior=True), _fp(extraction_type_prior=False)
    assert "extraction_type_prior" in on.components
    assert on.digest != off.digest        # a reused frozen brain must be invalidated when the A/B flips it


# ── CLI parse ─────────────────────────────────────────────────────────────────────────────────────────
def test_compare_parses_seed_vector_and_type_prior_flags():
    a = build_parser().parse_args(
        ["eval", "compare", "--seed-vector-a", "on", "--seed-vector-b", "off",
         "--type-prior-a", "on", "--type-prior-b", "off"])
    assert (a.seed_vector_a, a.seed_vector_b) == ("on", "off")
    assert (a.type_prior_a, a.type_prior_b) == ("on", "off")


def test_run_parses_seed_vector_and_type_prior_flags():
    r = build_parser().parse_args(["eval", "run", "--seed-vector", "off", "--type-prior", "off"])
    assert r.seed_vector == "off" and r.type_prior == "off"


# ── behavioral: the toggle gates the soft-prior block in the real EXTRACT prompt ─────────────────────
_SHORTLIST_MARKER = "REUSE one of the entity types this knowledge base already uses"


def _spy_llm():
    from stoa.providers.llm import FakeLLM

    class _Spy(FakeLLM):
        def __init__(self):
            super().__init__(responses=[""])
            self.structured_prompts: list[str] = []

        def complete_structured(self, prompt: str, *, schema: dict, tool_name: str) -> dict:
            self.structured_prompts.append(prompt)
            # A schema-valid minimal graph (one entity, no claims → no A/C required-claim fields needed).
            return {"entities": [{"name": "Acme", "type": "Organization", "summary": "s"}],
                    "relationships": [], "claims": []}

        def extract_prompt(self) -> str:
            return next(p for p in self.structured_prompts if "extract a knowledge graph" in p)

    return _Spy()


def _ingest_one(db_session, *, type_prior: bool):
    """Ingest one tiny doc into a freshly-seeded brain and return the captured EXTRACT prompt."""
    import uuid

    from stoa.config import Settings
    from stoa.ingest.pipeline import ingest
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.document import get_converter
    from stoa.repository import create_brain
    from stoa.vocab import seed_entity_types
    import tempfile

    llm = _spy_llm()
    brain = create_brain(db_session, name=f"tp-{type_prior}")
    db_session.flush()
    seed_entity_types(db_session, brain, embed_fn=llm.embed)   # stable (seed) vocab → non-empty shortlist
    db_session.flush()
    settings = Settings(_env_file=None, extraction_type_prior=type_prior, contextual_retrieval=False)
    with tempfile.TemporaryDirectory() as tmp:
        ingest(session=db_session, settings=settings, storage=FilesystemStorage(root=tmp),
               converter=get_converter(settings), llm=llm, brain_id=brain.id,
               filename="doc.md", raw_bytes=b"Acme is an organization based in Portland.",
               context_note="", denoise=False, mode="auto")
    return llm.extract_prompt()


def test_type_prior_on_injects_shortlist_block(db_session):
    prompt = _ingest_one(db_session, type_prior=True)
    assert _SHORTLIST_MARKER in prompt          # the brain's seed types are offered for reuse


def test_type_prior_off_omits_shortlist_block(db_session):
    prompt = _ingest_one(db_session, type_prior=False)
    assert _SHORTLIST_MARKER not in prompt       # byte-identical to the pre-F no-prior prompt (isolates F)
