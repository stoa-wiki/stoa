"""Per-brain runtime override with Settings fallback:
  * reconcile reads the brain's calibrated contradiction_max_distance (else Settings).
  * the commit pipeline threads the brain's calibrated suggest_sim AND high_sim into vocab
    canonicalization (else Settings / the module constant).
NULL calibration ⇒ byte-identical fallback (existing brains + the default Titan user unaffected).
"""
import math

from stoa.config import Settings
from stoa.repository import create_brain

DIM = 64


def _basis(i):
    v = [0.0] * DIM
    v[i] = 1.0
    return v


def _at_dist(base, off, d):
    cos = 1.0 - d
    sin = math.sqrt(max(0.0, 1.0 - cos * cos))
    v = [0.0] * DIM
    v[base] = cos
    v[off] = sin
    return v


# ── reconcile: calibrated contradiction ceiling ─────────────────────────────────────────────────────
def _run_reconcile(db_session, calibrated):
    from stoa.ingest.reconcile import reconcile
    from stoa.ingest.schemas import ExtractedClaim, ExtractionResult
    from stoa.models import Claim, Node
    from stoa.providers.llm import FakeLLM

    existing_text = "The CEO is Dana Reyes."
    new_text = "The CEO is Morgan Vale."
    # The new claim sits at cosine DISTANCE 0.50 from the existing one.
    vectors = {existing_text: _basis(0), new_text: _at_dist(0, 1, 0.50)}

    class _Scripted(FakeLLM):
        def __init__(self):
            super().__init__(responses=[], embed_dim=DIM)

        def embed(self, text):
            v = vectors.get(text)
            return v if v is not None else super().embed(text)

        def complete(self, prompt):
            return "CONTRADICTS"

    brain = create_brain(db_session, name="cal", embed_model_id="", embed_dim=DIM,
                         calibrated_thresholds=calibrated)
    db_session.flush()
    node = Node(brain_id=brain.id, name="CEO", type="entity")
    db_session.add(node)
    db_session.flush()
    db_session.add(Claim(brain_id=brain.id, node_id=node.id, text=existing_text, status="active"))
    db_session.flush()

    extraction = ExtractionResult(claims=[ExtractedClaim(entity="CEO", text=new_text)])
    settings = Settings(_env_file=None, reconcile_contradiction_prefilter=True,
                        reconcile_contradiction_max_distance=0.80)
    plan = reconcile(db_session, brain.id, extraction, _Scripted(), settings=settings)
    return plan.claims[0].contradicts_existing_id


def test_reconcile_calibrated_ceiling_skips_pair_below_it(db_session):
    # Calibrated ceiling 0.30 < the pair's distance 0.50 → the pre-filter SKIPS the LLM → NOT flagged.
    # (With the Settings ceiling 0.80 it would be flagged — so this proves the calibrated value is used.)
    got = _run_reconcile(db_session, {"contradiction_max_distance": 0.30})
    assert got is None


def test_reconcile_settings_fallback_when_calibration_null(db_session):
    # No calibration → Settings ceiling 0.80 >= distance 0.50 → LLM runs → CONTRADICTS → flagged.
    got = _run_reconcile(db_session, None)
    assert got is not None


def test_reconcile_calibrated_ceiling_above_distance_keeps_pair(db_session):
    # Calibrated ceiling 0.60 > distance 0.50 → kept → flagged (calibrated value honored, not skipped).
    got = _run_reconcile(db_session, {"contradiction_max_distance": 0.60})
    assert got is not None


# ── pipeline: thread suggest_sim + high_sim from the brain into canonicalization ─────────────────────
def _drive_commit(db_session, monkeypatch, calibrated):
    """Run a minimal _commit and capture the (suggest_sim, high_sim) threaded into vocab canonicalize."""
    import stoa.vocab as vocab
    from stoa.ingest.pipeline import _commit
    from stoa.ingest.schemas import ChunkText, PlannedEdge, ReconciledNode, WritePlan
    from stoa.models import Source
    from stoa.providers.llm import LLMProvider

    captured = {"entity": [], "relation": []}
    real_entity = vocab.canonicalize_entity_type
    real_relation = vocab.canonicalize_relation_type

    def spy_entity(*a, **kw):
        captured["entity"].append((kw.get("suggest_sim"), kw.get("high_sim")))
        return real_entity(*a, **kw)

    def spy_relation(*a, **kw):
        captured["relation"].append((kw.get("suggest_sim"), kw.get("high_sim")))
        return real_relation(*a, **kw)

    monkeypatch.setattr(vocab, "canonicalize_entity_type", spy_entity)
    monkeypatch.setattr(vocab, "canonicalize_relation_type", spy_relation)

    class _RecLLM(LLMProvider):
        def for_task(self, task):
            return self

        def for_embedder(self, model_id):
            return self

        def stream(self, prompt):
            yield "{}"

        def complete(self, prompt):
            return "{}"

        def embed(self, text):
            return [0.1] * DIM

        @property
        def inference_model_id(self):
            return "rec-infer"

        @property
        def embedding_model_id(self):
            return "rec-embed"

    brain = create_brain(db_session, name="b", embed_model_id="", embed_dim=DIM,
                         calibrated_thresholds=calibrated)
    db_session.flush()
    src = Source(brain_id=brain.id, title="t", storage_uri="mem://x", status="review")
    db_session.add(src)
    db_session.flush()

    plan = WritePlan(
        nodes=[ReconciledNode(name="Acme", type="company"),
               ReconciledNode(name="Bob", type="person")],
        edges=[PlannedEdge(source_name="Bob", target_name="Acme", relation="works_at")],
        claims=[])
    _commit(db_session, Settings(_env_file=None), _RecLLM(), brain.id, src,
            [ChunkText(text="hello world", ordinal=0)], plan, page_drafts=[])
    return captured


def test_pipeline_threads_calibrated_suggest_and_high_sim(db_session, monkeypatch):
    cap = _drive_commit(db_session, monkeypatch,
                        {"suggest_sim": 0.55, "high_sim": 0.77, "contradiction_max_distance": 0.44})
    assert cap["entity"], "expected entity-type canonicalization to run"
    assert cap["relation"], "expected relation-type canonicalization to run"
    for suggest, high in cap["entity"] + cap["relation"]:
        assert suggest == 0.55
        assert high == 0.77


def test_pipeline_falls_back_to_settings_and_constant_when_null(db_session, monkeypatch):
    from stoa.vocab import HIGH_SIM
    cap = _drive_commit(db_session, monkeypatch, None)
    default_suggest = Settings(_env_file=None).vocab_merge_suggest_min_similarity
    for suggest, high in cap["entity"] + cap["relation"]:
        assert suggest == default_suggest
        assert high == HIGH_SIM
