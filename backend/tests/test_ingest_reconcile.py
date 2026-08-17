import math

from stoa.config import Settings
from stoa.ingest.progress import ProgressReporter
from stoa.ingest.reconcile import reconcile
from stoa.ingest.schemas import ExtractionResult, ExtractedEntity, ExtractedClaim, ExtractedRelationship
from stoa.repository import create_brain
from stoa.models import Node, Claim
from stoa.providers.llm import FakeLLM

EMBED_DIM = 1024  # local fixture dim; matches FakeLLM's default embedding size


def _settings(**kw):
    return Settings(_env_file=None, **kw)


def _vec_at_distance(d: float) -> list[float]:
    """A unit vector whose cosine distance to _unit_e0() is exactly d (in span(e0, e1))."""
    cos = 1.0 - d
    sin = math.sqrt(max(0.0, 1.0 - cos * cos))
    v = [0.0] * EMBED_DIM
    v[0], v[1] = cos, sin
    return v


def _unit_e0() -> list[float]:
    v = [0.0] * EMBED_DIM
    v[0] = 1.0
    return v


def _basis(i: int) -> list[float]:
    """Unit vector along dimension i. Distinct basis vectors are orthogonal → cosine distance 1.0
    (mutually 'far'); a claim mapped to the same basis as another is at distance 0 ('same topic')."""
    v = [0.0] * EMBED_DIM
    v[i] = 1.0
    return v


class _FixedEmbedLLM(FakeLLM):
    """FakeLLM whose embed() always returns a controlled vector, so resolution-threshold
    tests can construct an exact cosine distance (hash embeddings can't hit 0.15)."""

    def __init__(self, vec: list[float], responses=None):
        super().__init__(responses=responses or [])
        self._vec = vec

    def embed(self, text: str) -> list[float]:
        return self._vec


class _ClaimEmbedLLM(FakeLLM):
    """FakeLLM for the G2 contradiction pre-filter tests. Two controls the plain FakeLLM lacks:

      * embed(text) returns a caller-supplied vector for known claim texts (so a test can place two
        claims at an EXACT cosine distance — the hash embedder is non-semantic and can't). Unknown
        text falls back to the hash embedder.
      * complete(prompt) is a SPY: it records every contradiction-check prompt it is asked, so a test
        can assert the LLM was (not) invoked on a given pair. It answers CONTRADICTS iff both texts of
        a configured contradictory pair appear in the prompt (the prompt embeds old + new verbatim),
        else CONSISTENT — order-independent, so it doesn't rely on the DB's claim iteration order.
    """

    def __init__(self, vectors: dict[str, list[float]], contradictions=()):
        super().__init__(responses=[])
        self._vectors = vectors
        self._contradictions = [tuple(p) for p in contradictions]
        self.complete_prompts: list[str] = []

    def embed(self, text: str) -> list[float]:
        vec = self._vectors.get(text)
        return vec if vec is not None else super().embed(text)

    def complete(self, prompt: str) -> str:
        self.complete_prompts.append(prompt)
        for old, new in self._contradictions:
            if old in prompt and new in prompt:
                return "CONTRADICTS"
        return "CONSISTENT"


class _SpyReporter(ProgressReporter):
    def __init__(self):
        self.steps: list[tuple[int, int]] = []
        self.details: list[str] = []

    def step(self, i, n, detail=""):
        self.steps.append((i, n))
        self.details.append(detail)


def test_reconcile_creates_new_nodes_when_brain_empty(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    extraction = ExtractionResult(
        entities=[ExtractedEntity(name="Alice", type="person", summary="Eng")],
        relationships=[ExtractedRelationship(source="Alice", target="Acme", relation="works_at")],
        claims=[ExtractedClaim(entity="Alice", text="Joined in 2020")],
    )
    plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]), settings=_settings())
    names = {n.name: n for n in plan.nodes}
    assert "Alice" in names and names["Alice"].existing_id is None
    # relationship target auto-creates a node entry too
    assert "Acme" in names
    assert plan.claims[0].entity_name == "Alice"


def test_reconcile_matches_existing_node_by_name(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    existing = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(existing); db_session.flush()
    extraction = ExtractionResult(entities=[ExtractedEntity(name="Alice", type="person")])
    plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]), settings=_settings())
    alice = next(n for n in plan.nodes if n.name == "Alice")
    assert alice.existing_id == existing.id


def test_reconcile_flags_contradiction(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    node = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(node); db_session.flush()
    old = Claim(brain_id=b.id, node_id=node.id, text="Alice joined in 2019")
    db_session.add(old); db_session.flush()
    # FakeLLM scripted to answer "yes contradicts" for the contradiction check. Pre-filter OFF: this
    # test uses the plain hash embedder (non-semantic), so it exercises the exhaustive check that the
    # verdict is surfaced. Detection WITH the pre-filter on is covered by the G2 tests below.
    extraction = ExtractionResult(claims=[ExtractedClaim(entity="Alice", text="Alice joined in 2020")])
    plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=["CONTRADICTS"]),
                     settings=_settings(reconcile_contradiction_prefilter=False))
    assert plan.claims[0].contradicts_existing_id == old.id


def test_reconcile_matches_existing_node_by_alias(db_session):
    # A learned alias (stored lowercased) resolves to an exact merge, no vector needed.
    b = create_brain(db_session, name="B"); db_session.flush()
    existing = Node(brain_id=b.id, name="Globex", type="org", aliases=["gbx"])
    db_session.add(existing); db_session.flush()
    extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
    plan = reconcile(db_session, b.id, extraction, FakeLLM(responses=[]), settings=_settings())
    gbx = next(n for n in plan.nodes if n.name == "GBX")
    assert gbx.existing_id == existing.id
    assert gbx.candidates == []  # exact/alias hit short-circuits vector work


def test_exact_match_wins_over_vector(db_session):
    # Exact name match never triggers candidate generation even in review mode.
    b = create_brain(db_session, name="B"); db_session.flush()
    existing = Node(brain_id=b.id, name="Alice", type="person", embedding=_unit_e0())
    db_session.add(existing); db_session.flush()
    extraction = ExtractionResult(entities=[ExtractedEntity(name="Alice", type="person")])
    llm = _FixedEmbedLLM(_unit_e0())
    plan = reconcile(db_session, b.id, extraction, llm, settings=_settings(),
                     compute_candidates=True)
    alice = next(n for n in plan.nodes if n.name == "Alice")
    assert alice.existing_id == existing.id and alice.candidates == []


def test_vector_candidate_pre_selected_within_autoaccept(db_session):
    # No exact/alias hit, but a near node within the auto-accept distance -> candidate + suggestion.
    b = create_brain(db_session, name="B"); db_session.flush()
    target = Node(brain_id=b.id, name="Globex", type="org", embedding=_unit_e0())
    db_session.add(target); db_session.flush()
    extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
    llm = _FixedEmbedLLM(_vec_at_distance(0.05))  # within autoaccept (0.10)
    plan = reconcile(db_session, b.id, extraction, llm, settings=_settings(),
                     compute_candidates=True)
    gbx = next(n for n in plan.nodes if n.name == "GBX")
    assert gbx.existing_id is None                      # fuzzy never sets existing_id
    assert [c.node_id for c in gbx.candidates] == [target.id]
    assert gbx.suggested_existing_id == target.id       # pre-selected


def test_vector_candidate_suggested_only_within_autoaccept(db_session):
    # Between autoaccept (0.10) and suggest (0.25): shown as a candidate but NOT pre-selected.
    b = create_brain(db_session, name="B"); db_session.flush()
    target = Node(brain_id=b.id, name="Globex", type="org", embedding=_unit_e0())
    db_session.add(target); db_session.flush()
    extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
    llm = _FixedEmbedLLM(_vec_at_distance(0.18))
    plan = reconcile(db_session, b.id, extraction, llm, settings=_settings(),
                     compute_candidates=True)
    gbx = next(n for n in plan.nodes if n.name == "GBX")
    assert [c.node_id for c in gbx.candidates] == [target.id]
    assert gbx.suggested_existing_id is None


def test_no_candidate_above_suggest_distance(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    db_session.add(Node(brain_id=b.id, name="Globex", type="org", embedding=_unit_e0()))
    db_session.flush()
    extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
    llm = _FixedEmbedLLM(_vec_at_distance(0.40))  # beyond suggest (0.25)
    plan = reconcile(db_session, b.id, extraction, llm, settings=_settings(),
                     compute_candidates=True)
    gbx = next(n for n in plan.nodes if n.name == "GBX")
    assert gbx.candidates == [] and gbx.suggested_existing_id is None


def test_candidates_not_computed_in_auto_mode(db_session):
    # compute_candidates=False (auto-ingest): no fuzzy work at all, even with a near node.
    b = create_brain(db_session, name="B"); db_session.flush()
    db_session.add(Node(brain_id=b.id, name="Globex", type="org", embedding=_unit_e0()))
    db_session.flush()
    extraction = ExtractionResult(entities=[ExtractedEntity(name="GBX", type="org")])
    llm = _FixedEmbedLLM(_vec_at_distance(0.02))
    plan = reconcile(db_session, b.id, extraction, llm, settings=_settings(),
                     compute_candidates=False)
    gbx = next(n for n in plan.nodes if n.name == "GBX")
    assert gbx.existing_id is None and gbx.candidates == [] and gbx.suggested_existing_id is None


def test_reconcile_review_mode_freezes_node_embedding(db_session):
    # Part A: a review-mode reconcile freezes the analyze-time entity embedding onto the
    # ReconciledNode so commit + the live preview can reuse it byte-for-byte (zero re-embed). Empty
    # brain → the entity has no exact hit → candidates are computed and the query vector is stored.
    b = create_brain(db_session, name="B"); db_session.flush()
    extraction = ExtractionResult(
        entities=[ExtractedEntity(name="Globex", type="org", summary="ticketing")])
    plan = reconcile(db_session, b.id, extraction, _FixedEmbedLLM(_unit_e0()),
                     settings=_settings(), compute_candidates=True)
    globex = next(n for n in plan.nodes if n.name == "Globex")
    assert globex.existing_id is None                 # new entity
    assert globex.embedding is not None               # analyze-time vector frozen on the node
    assert len(globex.embedding) == EMBED_DIM
    assert globex.embedding == _unit_e0()             # the exact query vector, not a recompute


def test_reconcile_auto_mode_does_not_freeze_embedding(db_session):
    # Auto-ingest (compute_candidates=False) does NO fuzzy work, so there's no frozen embedding —
    # commit falls back to embedding at write time (byte-identical because embeddings are deterministic).
    b = create_brain(db_session, name="B"); db_session.flush()
    extraction = ExtractionResult(
        entities=[ExtractedEntity(name="Globex", type="org", summary="ticketing")])
    plan = reconcile(db_session, b.id, extraction, _FixedEmbedLLM(_unit_e0()),
                     settings=_settings(), compute_candidates=False)
    globex = next(n for n in plan.nodes if n.name == "Globex")
    assert globex.embedding is None


def test_reconcile_reports_one_step_per_claim(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    extraction = ExtractionResult(claims=[
        ExtractedClaim(entity="Alice", text="c1"),
        ExtractedClaim(entity="Bob", text="c2"),
        ExtractedClaim(entity="Carol", text="c3"),
    ])
    spy = _SpyReporter()
    reconcile(db_session, b.id, extraction, FakeLLM(responses=[]), settings=_settings(), reporter=spy)
    # one step per claim, numbered 1..n with the correct total
    assert spy.steps == [(1, 3), (2, 3), (3, 3)]
    # the detail names the inference model that ran (provider-agnostic)
    assert all("via fake-inference" in d for d in spy.details)


# ── G2: contradiction pre-filter (embedding cosine gate before the LLM contradiction check) ──────────

def test_prefilter_similar_contradiction_is_checked_and_detected(db_session):
    # A genuine contradiction embedded CLOSE to the new claim survives the pre-filter and is still
    # LLM-checked (and detected); an unrelated existing claim embedded FAR is filtered out — so the
    # LLM runs on exactly ONE pair, not both. Pre-filter explicitly ON (shipped default is OFF).
    b = create_brain(db_session, name="B"); db_session.flush()
    node = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(node); db_session.flush()
    close = Claim(brain_id=b.id, node_id=node.id, text="Alice joined in 2019")
    far = Claim(brain_id=b.id, node_id=node.id, text="Alice lives in Berlin")
    db_session.add_all([close, far]); db_session.flush()
    new_text = "Alice joined in 2020"
    llm = _ClaimEmbedLLM(
        vectors={new_text: _unit_e0(),
                 "Alice joined in 2019": _vec_at_distance(0.05),    # within the 0.6 ceiling
                 "Alice lives in Berlin": _vec_at_distance(0.90)},  # beyond it
        contradictions=[("Alice joined in 2019", "Alice joined in 2020")])
    extraction = ExtractionResult(claims=[ExtractedClaim(entity="Alice", text=new_text)])
    plan = reconcile(db_session, b.id, extraction, llm,
                     settings=_settings(reconcile_contradiction_prefilter=True))
    assert plan.claims[0].contradicts_existing_id == close.id             # still detected
    assert len(llm.complete_prompts) == 1                                 # only the close pair reached the LLM
    assert "Alice joined in 2019" in llm.complete_prompts[0]
    assert "Alice lives in Berlin" not in "".join(llm.complete_prompts)   # unrelated never LLM-checked


def test_prefilter_skips_unrelated_claim_no_llm_call(db_session):
    # An existing claim clearly unrelated (cosine distance beyond the ceiling) is filtered out: the
    # LLM contradiction check is NOT invoked on it (spy count == 0). The fake WOULD answer CONTRADICTS
    # if it were ever asked about this pair, so a None result proves the pair was skipped — not merely
    # judged consistent.
    b = create_brain(db_session, name="B"); db_session.flush()
    node = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(node); db_session.flush()
    unrelated = Claim(brain_id=b.id, node_id=node.id, text="Alice lives in Berlin")
    db_session.add(unrelated); db_session.flush()
    new_text = "Alice joined in 2020"
    llm = _ClaimEmbedLLM(
        vectors={new_text: _unit_e0(), "Alice lives in Berlin": _vec_at_distance(0.90)},
        contradictions=[("Alice lives in Berlin", "Alice joined in 2020")])
    extraction = ExtractionResult(claims=[ExtractedClaim(entity="Alice", text=new_text)])
    plan = reconcile(db_session, b.id, extraction, llm,
                     settings=_settings(reconcile_contradiction_prefilter=True))
    assert llm.complete_prompts == []                        # LLM never called on the filtered claim
    assert plan.claims[0].contradicts_existing_id is None


def test_prefilter_parity_no_true_contradiction_lost_and_fewer_llm_calls(db_session):
    # Anti-false-negative: over a fixture with two genuine contradictions (embedded close to their
    # targets) plus unrelated noise (orthogonal → far), the pre-filter (ON) detects the SAME
    # contradictions as the exhaustive path (OFF) — zero true contradictions lost — while making
    # strictly fewer LLM calls. reconcile() is non-mutating, so ON and OFF run against one brain state.
    b = create_brain(db_session, name="B"); db_session.flush()
    node = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(node); db_session.flush()
    joined19 = Claim(brain_id=b.id, node_id=node.id, text="Alice joined in 2019")
    manages_a = Claim(brain_id=b.id, node_id=node.id, text="Alice manages team A")
    berlin = Claim(brain_id=b.id, node_id=node.id, text="Alice lives in Berlin")
    french = Claim(brain_id=b.id, node_id=node.id, text="Alice speaks French")
    coffee = Claim(brain_id=b.id, node_id=node.id, text="Alice drinks coffee")
    db_session.add_all([joined19, manages_a, berlin, french, coffee]); db_session.flush()
    # New claims: two contradict an existing claim (same basis as their target), one is a brand-new
    # topic orthogonal to everything (contradicts nothing).
    vectors = {
        "Alice joined in 2020": _basis(0), "Alice joined in 2019": _basis(0),
        "Alice manages team B": _basis(1), "Alice manages team A": _basis(1),
        "Alice lives in Berlin": _basis(2), "Alice speaks French": _basis(3),
        "Alice drinks coffee": _basis(4), "Alice enjoys hiking": _basis(5),
    }
    contradictions = [("Alice joined in 2019", "Alice joined in 2020"),
                      ("Alice manages team A", "Alice manages team B")]
    extraction = ExtractionResult(claims=[
        ExtractedClaim(entity="Alice", text="Alice joined in 2020"),
        ExtractedClaim(entity="Alice", text="Alice manages team B"),
        ExtractedClaim(entity="Alice", text="Alice enjoys hiking"),
    ])
    on_llm = _ClaimEmbedLLM(vectors=dict(vectors), contradictions=contradictions)
    on_plan = reconcile(db_session, b.id, extraction, on_llm,
                        settings=_settings(reconcile_contradiction_prefilter=True))
    off_llm = _ClaimEmbedLLM(vectors=dict(vectors), contradictions=contradictions)
    off_plan = reconcile(db_session, b.id, extraction, off_llm,
                         settings=_settings(reconcile_contradiction_prefilter=False))

    on_detected = [pc.contradicts_existing_id for pc in on_plan.claims]
    off_detected = [pc.contradicts_existing_id for pc in off_plan.claims]
    assert on_detected == off_detected                       # PARITY: identical contradictions found
    assert on_detected == [joined19.id, manages_a.id, None]  # and they are the right ones
    assert len(on_llm.complete_prompts) < len(off_llm.complete_prompts)   # the pre-filter saved LLM calls
    assert len(on_llm.complete_prompts) == 2                 # ON: only the two close pairs


def test_prefilter_threshold_boundary(db_session):
    # Boundary semantics: an existing claim exactly AT the ceiling is KEPT (LLM-checked); one just
    # BEYOND it is filtered (skipped). The skip is a strict `distance > ceiling`. Explicit ceiling so
    # the boundary is exact regardless of the default. No contradictions configured (all CONSISTENT),
    # so the exhaustive path would check both — the pre-filter is what drops the beyond-ceiling one.
    b = create_brain(db_session, name="B"); db_session.flush()
    node = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(node); db_session.flush()
    at = Claim(brain_id=b.id, node_id=node.id, text="claim at boundary")
    beyond = Claim(brain_id=b.id, node_id=node.id, text="claim beyond boundary")
    db_session.add_all([at, beyond]); db_session.flush()
    new_text = "the new claim"
    llm = _ClaimEmbedLLM(vectors={
        new_text: _unit_e0(),
        "claim at boundary": _vec_at_distance(0.50),        # == ceiling → kept
        "claim beyond boundary": _vec_at_distance(0.51),    # > ceiling → filtered
    })
    extraction = ExtractionResult(claims=[ExtractedClaim(entity="Alice", text=new_text)])
    reconcile(db_session, b.id, extraction, llm,
              settings=_settings(reconcile_contradiction_prefilter=True,
                                 reconcile_contradiction_max_distance=0.50))
    checked = "".join(llm.complete_prompts)
    assert "claim at boundary" in checked                   # at-ceiling kept
    assert "claim beyond boundary" not in checked           # beyond-ceiling filtered
    assert len(llm.complete_prompts) == 1


def test_default_contradiction_ceiling_recalibrated_for_titan():
    # Finding 1 (recalibration): a real value-substitution contradiction on the DEFAULT OSS embedder
    # (Bedrock Titan v2) sits at cosine distance ~0.75 ("The CEO is Dana Reyes." vs "…Morgan Vale." =
    # 0.754, measured). The DEFAULT ceiling must be recalibrated ABOVE that band so ON never drops a
    # genuine contradiction (contradictions_lost == 0). Grounded on the observed Titan distances.
    assert Settings(_env_file=None).reconcile_contradiction_max_distance >= 0.75


def test_default_ceiling_keeps_titan_same_attribute_contradiction(db_session):
    # At the recalibrated DEFAULT ceiling, a same-attribute value-substitution contradiction sitting at
    # the observed Titan distance (~0.75) is KEPT (LLM-checked) and its contradiction is NOT lost.
    # Provider-free + deterministic: scripted at distance 0.75 via the controlled embedder.
    b = create_brain(db_session, name="B"); db_session.flush()
    node = Node(brain_id=b.id, name="Org", type="organization")
    db_session.add(node); db_session.flush()
    existing = Claim(brain_id=b.id, node_id=node.id, text="The CEO is Dana Reyes.")
    db_session.add(existing); db_session.flush()
    new_text = "The CEO is Morgan Vale."
    llm = _ClaimEmbedLLM(
        vectors={new_text: _unit_e0(), "The CEO is Dana Reyes.": _vec_at_distance(0.75)},
        contradictions=[("The CEO is Dana Reyes.", new_text)])
    extraction = ExtractionResult(claims=[ExtractedClaim(entity="Org", text=new_text)])
    plan = reconcile(db_session, b.id, extraction, llm,   # DEFAULT settings (the shipped ceiling)
                     settings=_settings(reconcile_contradiction_prefilter=True))
    assert "The CEO is Dana Reyes." in "".join(llm.complete_prompts)   # kept → LLM-checked
    assert plan.claims[0].contradicts_existing_id == existing.id       # contradiction NOT lost


def test_prefilter_off_checks_even_unrelated_claims(db_session):
    # Toggle OFF restores today's exhaustive check: even an existing claim far in embedding space is
    # LLM-checked, so a contradiction the pre-filter would have skipped is still found. Contrast with
    # test_prefilter_skips_unrelated_claim_no_llm_call (same fixture, pre-filter ON → not checked).
    b = create_brain(db_session, name="B"); db_session.flush()
    node = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(node); db_session.flush()
    far = Claim(brain_id=b.id, node_id=node.id, text="Alice lives in Berlin")
    db_session.add(far); db_session.flush()
    new_text = "Alice joined in 2020"
    llm = _ClaimEmbedLLM(
        vectors={new_text: _unit_e0(), "Alice lives in Berlin": _vec_at_distance(0.90)},
        contradictions=[("Alice lives in Berlin", "Alice joined in 2020")])
    extraction = ExtractionResult(claims=[ExtractedClaim(entity="Alice", text=new_text)])
    plan = reconcile(db_session, b.id, extraction, llm,
                     settings=_settings(reconcile_contradiction_prefilter=False))
    assert len(llm.complete_prompts) == 1                    # exhaustive: the far claim WAS checked
    assert plan.claims[0].contradicts_existing_id == far.id  # and its contradiction found
