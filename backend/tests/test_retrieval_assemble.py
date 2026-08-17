from stoa.retrieval.assemble import assemble_context
from stoa.retrieval.schemas import SeedHit, GraphContextNode


def _seed(text, title="notes.txt", kind="chunk", rid="a"):
    return SeedHit(kind=kind, ref_id=rid, brain_id="b", text=text, score=0.1, source_title=title)


def test_assembles_numbered_citations_from_seeds():
    cb = assemble_context([_seed("Alice joined Acme in 2020", rid="c1")], [], budget_tokens=10_000)
    assert "[1]" in cb.text
    assert "Alice joined Acme in 2020" in cb.text
    assert cb.citations[0].n == 1
    assert cb.citations[0].ref == "chunk:c1"


def test_includes_graph_nodes_with_claims_and_relations():
    gn = GraphContextNode(node_id="n1", brain_id="b", name="Alice", type="person",
                          summary="Engineer", relations=["works_at -> Acme"],
                          claims=["Joined Acme in 2020"])
    cb = assemble_context([], [gn], budget_tokens=10_000)
    assert "Alice" in cb.text
    assert "works_at -> Acme" in cb.text
    assert "Joined Acme in 2020" in cb.text


def test_renders_valid_time_interval_in_knowledge_graph_section():
    # Answer-level temporal context: a claim string that already carries its interval (folded in at the
    # graph layer) is rendered verbatim under "claim:" so the synthesis prompt can see the time context.
    gn = GraphContextNode(node_id="n1", brain_id="b", name="Alice", type="person",
                          claims=["Alice is CEO (since 2022)", "Alice was CTO (2018–2022)"])
    cb = assemble_context([], [gn], budget_tokens=10_000)
    assert "claim: Alice is CEO (since 2022)" in cb.text
    assert "claim: Alice was CTO (2018–2022)" in cb.text  # EN-DASH preserved through assembly


def test_respects_token_budget():
    seeds = [_seed("word " * 200, rid=f"c{i}") for i in range(20)]   # ~each seed hundreds of tokens
    cb = assemble_context(seeds, [], budget_tokens=300, model_id="us.anthropic.claude-opus-4-8")
    assert len(cb.citations) < 20   # truncated by the token budget


def test_dedupes_identical_seed_text():
    seeds = [_seed("same fact", rid="c1"), _seed("same fact", rid="c2")]
    cb = assemble_context(seeds, [], budget_tokens=10_000)
    assert cb.text.count("same fact") == 1


def test_all_eight_seeds_fit_under_default_token_budget():
    # The bug fix: ~512-token seeds × 8 ≈ 4k tokens, well under the 8000 default → none dropped
    # (the old 12k-CHAR budget dropped ~2 of the 8). Seeds are textually distinct (per-seed marker)
    # so dedup doesn't collapse them — this exercises the budget, not the dedup.
    seeds = [_seed(f"Seed {i}. " + "word " * 400, rid=f"c{i}") for i in range(8)]
    cb = assemble_context(seeds, [], budget_tokens=8000, model_id="us.anthropic.claude-opus-4-8")
    assert len(cb.citations) == 8


def test_model_id_none_uses_char_heuristic_and_still_bounds():
    seeds = [_seed("word " * 50, rid=f"c{i}") for i in range(8)]
    cb = assemble_context(seeds, [], budget_tokens=100, model_id=None)
    assert len(cb.citations) >= 1   # char/4 path works, doesn't crash or drop everything


def test_brain_id_populated_from_seed_without_map():
    # Single-brain, no map: brain_id still set off the seed; brain_name stays "".
    cb = assemble_context([_seed("fact one", rid="c1")], [], budget_tokens=10_000)
    assert cb.citations[0].brain_id == "b"
    assert cb.citations[0].brain_name == ""


def test_brain_name_populated_from_map_multi_brain():
    s1 = SeedHit(kind="chunk", ref_id="c1", brain_id="b1", text="fact one",
                 score=0.1, source_title="a.txt")
    s2 = SeedHit(kind="chunk", ref_id="c2", brain_id="b2", text="fact two",
                 score=0.2, source_title="b.txt")
    cb = assemble_context([s1, s2], [], budget_tokens=10_000,
                          brain_names={"b1": "Work", "b2": "Personal"})
    by_ref = {c.ref: c for c in cb.citations}
    assert by_ref["chunk:c1"].brain_id == "b1"
    assert by_ref["chunk:c1"].brain_name == "Work"
    assert by_ref["chunk:c2"].brain_id == "b2"
    assert by_ref["chunk:c2"].brain_name == "Personal"


def test_unknown_brain_id_yields_empty_name_but_keeps_id():
    cb = assemble_context([_seed("fact", rid="c1")], [], budget_tokens=10_000,
                          brain_names={"other": "Elsewhere"})
    assert cb.citations[0].brain_id == "b"
    assert cb.citations[0].brain_name == ""   # "b" not in the map


def test_brain_name_map_does_not_change_text_or_order_or_refs():
    # THE BYTE-IDENTITY GUARD: the new fields are pure display metadata — the assembled
    # prompt text, and each citation's n / ref / source_title / order, are identical with vs.
    # without the map. Proves this can never move ranking or the answer.
    seeds = [SeedHit(kind="chunk", ref_id=f"c{i}", brain_id=f"b{i}", text=f"distinct fact {i}",
                     score=0.1 * i, source_title=f"src{i}.txt") for i in range(4)]
    without = assemble_context(seeds, [], budget_tokens=10_000)
    with_map = assemble_context(seeds, [], budget_tokens=10_000,
                                brain_names={f"b{i}": f"Brain {i}" for i in range(4)})
    assert with_map.text == without.text
    assert [(c.n, c.ref, c.source_title) for c in with_map.citations] == \
           [(c.n, c.ref, c.source_title) for c in without.citations]
