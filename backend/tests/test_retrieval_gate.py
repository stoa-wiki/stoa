from stoa.retrieval.gate import retrieval_gate, GateDecision, _is_exact_term, _cross_arm_agreement
from stoa.retrieval.schemas import SeedHit


def _hit(ref, kind="chunk"):
    return SeedHit(kind=kind, ref_id=ref, brain_id="b", text="t", score=0.0, source_title="s")


# --- Family A: exact-term heuristics (governs the RERANKER) ---

def test_exact_term_detects_quoted_phrase():
    assert _is_exact_term('what does "ORI-429" mean?')
    assert _is_exact_term("the error 'HEL-503'")


def test_exact_term_detects_identifier_patterns():
    assert _is_exact_term("what is error HEL-503?")        # code
    assert _is_exact_term("error family ORI-4xx")          # code family
    assert _is_exact_term("the file src/foo/bar.py")       # path
    assert _is_exact_term("Foo::bar method")               # scoped identifier
    assert _is_exact_term("version v2.1.0 changes")        # version
    assert _is_exact_term("uuid 550e8400-e29b-41d4-a716-446655440000")
    assert _is_exact_term("the flag 0xDEADBEEF")           # hex


def test_exact_term_false_on_plain_conceptual_question():
    # No structural tells — must NOT trip (false positive only suppresses an off-by-default reranker,
    # but we still want high precision so conceptual queries get the reranker when it's enabled).
    assert not _is_exact_term("what is our deployment philosophy?")
    assert not _is_exact_term("which datastore does the notifications platform use?")
    assert not _is_exact_term("summarize the Q3 retrospective")


def test_exact_term_false_on_contractions():
    # Apostrophes in contractions must NOT be treated as quote delimiters — these are plain
    # conversational questions that should keep the reranker (high-precision requirement).
    assert not _is_exact_term("what's the team's datastore?")
    assert not _is_exact_term("who's the lead and what's the region?")
    assert not _is_exact_term("who's the owner of Dave's project?")
    assert not _is_exact_term("isn't that the orion team's call?")


def test_exact_term_still_detects_genuine_single_quoted_phrase():
    # A genuine single-quoted phrase (opening quote at a word boundary) must still trip.
    assert _is_exact_term("the error 'HEL-503'")
    assert _is_exact_term("find the doc titled 'deployment runbook'")


# --- Family B: cross-arm agreement (calibration-free, rank-based; governs BOTH) ---

def test_agreement_high_when_arms_share_top_hits():
    # two arms (vector, lexical), both rank the same chunks in their top-3
    vec = [_hit("a"), _hit("b"), _hit("c")]
    lex = [_hit("a"), _hit("b"), _hit("d")]
    # shared in top-3: {a, b} -> overlap 2
    assert _cross_arm_agreement([vec, lex], topk=3) == 2


def test_agreement_zero_when_arms_disagree():
    vec = [_hit("a"), _hit("b"), _hit("c")]
    lex = [_hit("x"), _hit("y"), _hit("z")]
    assert _cross_arm_agreement([vec, lex], topk=3) == 0


def test_agreement_single_arm_is_zero():
    # one arm only (lexical off / one empty) -> no agreement signal -> 0 (never manufacture confidence)
    assert _cross_arm_agreement([[_hit("a"), _hit("b")]], topk=3) == 0
    assert _cross_arm_agreement([], topk=3) == 0


def test_agreement_three_arms_counts_keys_shared_by_at_least_two():
    # The real pipeline produces 3+ arms (one vector arm per embedder group + one lexical arm).
    # Semantics: a key counts when it appears in the top-k of AT LEAST TWO arms (not all). Pin it
    # so a future refactor to majority/all-arms semantics can't silently change the gate.
    a = [_hit("x")]; b = [_hit("x")]; c = [_hit("z")]   # x in 2 of 3 arms; z in only 1
    assert _cross_arm_agreement([a, b, c], topk=3) == 1


def test_agreement_negative_topk_is_safe():
    # A negative topk must not silently do a wrong slice; treated as "no top-k" -> 0.
    a = [_hit("x"), _hit("y")]; b = [_hit("x"), _hit("y")]
    assert _cross_arm_agreement([a, b], topk=-1) == 0
    assert _cross_arm_agreement([a, b], topk=0) == 0


# --- The decision table ---

def test_decision_exact_term_suppresses_rerank_only():
    # exact-term -> skip rerank; PPR decided by confidence (here arms disagree -> low conf -> ppr ON)
    vec = [_hit("a")]; lex = [_hit("x")]
    d = retrieval_gate('error "HEL-503"', [vec, lex], agreement_topk=3, agreement_min=2)
    assert d.rerank is False
    assert d.ppr is True            # not confident -> still allow PPR (independence)
    assert "exact-term" in d.reason


def test_decision_confident_suppresses_both():
    vec = [_hit("a"), _hit("b"), _hit("c")]
    lex = [_hit("a"), _hit("b"), _hit("c")]      # overlap 3 >= min 2 -> confident
    d = retrieval_gate("which datastore does Orion use?", [vec, lex], agreement_topk=3, agreement_min=2)
    assert d.rerank is False
    assert d.ppr is False
    assert "confiden" in d.reason.lower()


def test_decision_ambiguous_permits_both():
    vec = [_hit("a"), _hit("b")]; lex = [_hit("x"), _hit("y")]   # overlap 0 < min, no exact-term
    d = retrieval_gate("what connects the Orion lead to the datastore?", [vec, lex],
                       agreement_topk=3, agreement_min=2)
    assert d.rerank is True
    assert d.ppr is True


def test_decision_independence_exact_term_but_low_agreement_still_ppr():
    # an identifier query that is ALSO multi-hop-ish (low agreement): rerank off (harm), ppr ON
    vec = [_hit("a")]; lex = [_hit("z")]
    d = retrieval_gate("which platform emits HEL-503 and who owns it?", [vec, lex],
                       agreement_topk=3, agreement_min=2)
    assert d.rerank is False and d.ppr is True
