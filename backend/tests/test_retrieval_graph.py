import importlib.util
from datetime import datetime, timezone

import pytest

from stoa.config import Settings
from stoa.retrieval.graph import expand_graph, nodes_for_chunks
from stoa.repository import create_brain
from stoa.models import Source, Chunk, Node, Edge, Claim
from stoa.providers.llm import FakeLLM


def _fastembed_available() -> bool:
    return importlib.util.find_spec("fastembed") is not None


def test_expand_graph_pulls_neighbors_claims_and_relations(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person", summary="Engineer")
    acme = Node(brain_id=b.id, name="Acme", type="org")
    db_session.add_all([alice, acme]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at"))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Joined Acme in 2020", status="active"))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="OLD", status="superseded"))
    db_session.flush()

    ctx = expand_graph(db_session, [b.id], [alice.id])
    alice_ctx = next(c for c in ctx if c.name == "Alice")
    assert "Joined Acme in 2020" in alice_ctx.claims
    assert "OLD" not in alice_ctx.claims  # superseded excluded
    assert any("works_at" in r and "Acme" in r for r in alice_ctx.relations)
    # neighbor Acme is included in the expanded set
    assert any(c.name == "Acme" for c in ctx)


# --- Answer-level temporal context: valid-time interval folded into the graph-claim string -----------
# A claim carrying valid-time gets its interval appended (so the synthesis prompt can contrast
# open/ongoing vs closed/historical values). A claim WITHOUT valid-time is byte-identical to today.


def test_expand_graph_appends_valid_time_interval_to_open_claim(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(alice); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Alice is CEO", status="active",
                         valid_from=datetime(2022, 1, 1, tzinfo=timezone.utc), valid_to=None,
                         valid_precision="year"))
    db_session.flush()

    alice_ctx = next(c for c in expand_graph(db_session, [b.id], [alice.id]) if c.name == "Alice")
    assert alice_ctx.claims == ["Alice is CEO (since 2022)"]


def test_expand_graph_appends_closed_interval_with_en_dash(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(alice); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Alice was CTO", status="active",
                         valid_from=datetime(2018, 1, 1, tzinfo=timezone.utc),
                         valid_to=datetime(2022, 1, 1, tzinfo=timezone.utc),
                         valid_precision="year"))
    db_session.flush()

    alice_ctx = next(c for c in expand_graph(db_session, [b.id], [alice.id]) if c.name == "Alice")
    assert alice_ctx.claims == ["Alice was CTO (2018–2022)"]  # EN-DASH


def test_expand_graph_claim_without_valid_time_is_byte_identical(db_session):
    # THE REGRESSION GUARD: a claim with NO valid-time renders exactly as before — bare text, no
    # trailing "(...)" annotation of any kind.
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(alice); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Alice is an engineer", status="active"))
    db_session.flush()

    alice_ctx = next(c for c in expand_graph(db_session, [b.id], [alice.id]) if c.name == "Alice")
    assert alice_ctx.claims == ["Alice is an engineer"]


def test_expand_graph_default_depth_is_one_hop(db_session):
    # Alice -> Acme -> City. From Alice, default depth (1) reaches Acme but NOT City.
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person")
    acme = Node(brain_id=b.id, name="Acme", type="org")
    city = Node(brain_id=b.id, name="Metropolis", type="place")
    db_session.add_all([alice, acme, city]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at"))
    db_session.add(Edge(brain_id=b.id, src_node_id=acme.id, dst_node_id=city.id, relation="located_in"))
    db_session.flush()

    names = {c.name for c in expand_graph(db_session, [b.id], [alice.id])}
    assert names == {"Alice", "Acme"}  # depth 1: City (2 hops) excluded


def test_expand_graph_multi_hop_reaches_further(db_session):
    # Same chain; depth=2 from Alice now also pulls in City (2 hops away).
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person")
    acme = Node(brain_id=b.id, name="Acme", type="org")
    city = Node(brain_id=b.id, name="Metropolis", type="place")
    db_session.add_all([alice, acme, city]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at"))
    db_session.add(Edge(brain_id=b.id, src_node_id=acme.id, dst_node_id=city.id, relation="located_in"))
    db_session.flush()

    names = {c.name for c in expand_graph(db_session, [b.id], [alice.id], depth=2)}
    assert names == {"Alice", "Acme", "Metropolis"}
    # relations rendered for the full expanded set, not just seed-adjacent edges:
    acme_ctx = next(c for c in expand_graph(db_session, [b.id], [alice.id], depth=2) if c.name == "Acme")
    assert any("located_in" in r and "Metropolis" in r for r in acme_ctx.relations)


def test_expand_graph_handles_cycles(db_session):
    # A -> B -> A cycle must terminate and not duplicate nodes even at high depth.
    b = create_brain(db_session, name="B"); db_session.flush()
    a = Node(brain_id=b.id, name="A", type="entity")
    bb = Node(brain_id=b.id, name="Bee", type="entity")
    db_session.add_all([a, bb]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=a.id, dst_node_id=bb.id, relation="rel"))
    db_session.add(Edge(brain_id=b.id, src_node_id=bb.id, dst_node_id=a.id, relation="rel"))
    db_session.flush()

    ctx = expand_graph(db_session, [b.id], [a.id], depth=5)
    names = [c.name for c in ctx]
    assert sorted(names) == ["A", "Bee"]  # both, each exactly once


def test_expand_graph_depth_respects_brain_scope(db_session):
    # An edge in a DIFFERENT brain must not be traversed even at depth 2.
    b1 = create_brain(db_session, name="B1"); b2 = create_brain(db_session, name="B2")
    db_session.flush()
    alice = Node(brain_id=b1.id, name="Alice", type="person")
    acme = Node(brain_id=b1.id, name="Acme", type="org")
    other = Node(brain_id=b2.id, name="Other", type="org")
    db_session.add_all([alice, acme, other]); db_session.flush()
    db_session.add(Edge(brain_id=b1.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at"))
    # cross-brain edge should be impossible in practice, but assert scoping holds anyway:
    db_session.add(Edge(brain_id=b2.id, src_node_id=acme.id, dst_node_id=other.id, relation="x"))
    db_session.flush()

    names = {c.name for c in expand_graph(db_session, [b1.id], [alice.id], depth=2)}
    assert "Other" not in names


def test_nodes_for_chunks_maps_chunk_text_to_named_nodes(db_session):
    # When a seed chunk's source produced nodes, we can seed graph expansion from them.
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(n); db_session.flush()
    # Map by name occurrence in chunk text
    ids = nodes_for_chunks(db_session, [b.id], ["Alice joined Acme in 2020"])
    assert n.id in ids


# --- G1: vector node-seeding (synonym/paraphrase recall) ---------------------------------
# nodes_for_chunks originally seeded the graph walk by SUBSTRING match on node names, so an
# entity referenced only by a synonym/paraphrase was silently missed and its subgraph lost.
# Vector (cosine) seeding on the seed-chunk embeddings closes that, UNIONed with substring hits
# (belt-and-suspenders: exact-name seeding is never regressed). Brain-scoped; embedding-less nodes
# are skipped. FakeLLM hash-embeddings are near-orthogonal for different text, so we build the
# near/far relationship deliberately via the embedded text (mirrors test_ingest_resolve).


def test_vector_seeding_reaches_synonym_node_not_a_substring(db_session):
    # An entity stored as "Automobile" but referenced in the seed chunk only by the synonym "car"
    # (no "automobile" substring) IS seeded under vector seeding, and is NOT under substring-only.
    llm = FakeLLM(responses=[])
    b = create_brain(db_session, name="B"); db_session.flush()
    car = Node(brain_id=b.id, name="Automobile", type="thing",
               embedding=llm.embed("Automobile vehicle"))
    db_session.add(car); db_session.flush()

    chunk_text = "The car is parked outside."
    assert "automobile" not in chunk_text.lower()                # synonym, not a substring
    near = llm.embed("Automobile vehicle")                       # embedding-near the node (dist ~0)

    ids_vec = nodes_for_chunks(db_session, [b.id], [chunk_text],
                               chunk_embeddings=[near], settings=Settings(_env_file=None))
    assert car.id in ids_vec                                     # vector seeding reaches it

    ids_sub = nodes_for_chunks(db_session, [b.id], [chunk_text], chunk_embeddings=[near],
                               settings=Settings(_env_file=None, retrieval_seed_vector=False))
    assert car.id not in ids_sub                                 # substring-only misses it (the bug)


def test_retrieve_populates_trace_seed_node_ids(db_session):
    # RetrievalTrace.seed_node_ids surfaces the nodes_for_chunks output through the real retrieve()
    # path: with vector seeding ON the synonym-referenced node ("Automobile", reached only via the
    # "car" chunk's embedding) is in trace.seed_node_ids; with it OFF the substring-only seed misses
    # it. This is the handle the eval harness scores as node_seed_recall.
    from stoa.retrieval.pipeline import retrieve
    llm = FakeLLM(responses=["The car is fast [1]."])
    b = create_brain(db_session, name="B"); db_session.flush()
    src = Source(brain_id=b.id, title="cars.md", storage_uri="mem://c")
    db_session.add(src); db_session.flush()
    emb = FakeLLM(responses=[]).embed("Automobile vehicle")
    chunk_text = "The car is parked outside and it is very fast."
    assert "automobile" not in chunk_text.lower()
    db_session.add(Chunk(brain_id=b.id, source_id=src.id, ordinal=0, text=chunk_text, embedding=emb))
    car = Node(brain_id=b.id, name="Automobile", type="thing", embedding=emb)
    db_session.add(car); db_session.flush()

    r_on = retrieve(session=db_session, settings=Settings(_env_file=None, retrieval_seed_vector=True),
                    llm=llm, brain_ids=[b.id], question="Automobile vehicle")
    assert str(car.id) in r_on.trace.seed_node_ids

    r_off = retrieve(session=db_session, settings=Settings(_env_file=None, retrieval_seed_vector=False),
                     llm=llm, brain_ids=[b.id], question="Automobile vehicle")
    assert str(car.id) not in r_off.trace.seed_node_ids


def test_vector_seeding_preserves_exact_name_seeding(db_session):
    # No regression: an exact-name substring hit is always kept, even when the chunk embedding is
    # far (unrelated) AND with vector seeding turned off entirely.
    llm = FakeLLM(responses=[])
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person", embedding=llm.embed("Alice"))
    db_session.add(alice); db_session.flush()

    far = llm.embed("something totally unrelated")
    ids_on = nodes_for_chunks(db_session, [b.id], ["Alice joined Acme in 2020"],
                              chunk_embeddings=[far], settings=Settings(_env_file=None))
    assert alice.id in ids_on

    ids_off = nodes_for_chunks(db_session, [b.id], ["Alice joined Acme in 2020"],
                               chunk_embeddings=[], settings=Settings(_env_file=None, retrieval_seed_vector=False))
    assert alice.id in ids_off


def test_vector_seeding_never_crosses_brain(db_session):
    # A node in ANOTHER brain that is embedding-near the seed chunk must never be seeded.
    llm = FakeLLM(responses=[])
    b1 = create_brain(db_session, name="B1"); b2 = create_brain(db_session, name="B2")
    db_session.flush()
    other = Node(brain_id=b2.id, name="Gizmo", type="thing", embedding=llm.embed("Gizmo widget"))
    db_session.add(other); db_session.flush()

    ids = nodes_for_chunks(db_session, [b1.id], ["the whatsit performs well"],
                           chunk_embeddings=[llm.embed("Gizmo widget")], settings=Settings(_env_file=None))
    assert other.id not in ids
    assert ids == []                                             # nothing seeded in b1 at all


def test_vector_seeding_skips_nodes_without_embeddings(db_session):
    # A node with no embedding is skipped by the vector query (only the embedded one is seeded);
    # neither node's name is a substring of the chunk text.
    llm = FakeLLM(responses=[])
    b = create_brain(db_session, name="B"); db_session.flush()
    embedded = Node(brain_id=b.id, name="Gizmo", type="thing", embedding=llm.embed("Gizmo widget"))
    no_vec = Node(brain_id=b.id, name="Gadget", type="thing", embedding=None)
    db_session.add_all([embedded, no_vec]); db_session.flush()

    ids = nodes_for_chunks(db_session, [b.id], ["the doohickey works"],
                           chunk_embeddings=[llm.embed("Gizmo widget")], settings=Settings(_env_file=None))
    assert embedded.id in ids
    assert no_vec.id not in ids


def test_vector_seeding_handles_empty_inputs(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    s = Settings(_env_file=None)
    assert nodes_for_chunks(db_session, [b.id], [], chunk_embeddings=[], settings=s) == []
    assert nodes_for_chunks(db_session, [b.id], [], chunk_embeddings=None, settings=s) == []
    # omitting the new params entirely preserves the original substring-only signature/behavior
    assert nodes_for_chunks(db_session, [b.id], []) == []


def test_seed_vector_config_defaults_and_env_override(monkeypatch):
    s = Settings(_env_file=None)
    assert s.retrieval_seed_vector is True                       # default ON (invisible, strictly-better recall)
    assert s.retrieval_seed_max_distance == 0.25                 # starts from resolution_suggest_distance
    assert s.retrieval_seed_vector_k == 5
    monkeypatch.setenv("STOA_RETRIEVAL_SEED_VECTOR", "false")
    monkeypatch.setenv("STOA_RETRIEVAL_SEED_MAX_DISTANCE", "0.30")
    monkeypatch.setenv("STOA_RETRIEVAL_SEED_VECTOR_K", "8")
    s2 = Settings(_env_file=None)
    assert s2.retrieval_seed_vector is False
    assert s2.retrieval_seed_max_distance == 0.30
    assert s2.retrieval_seed_vector_k == 8


# --- G1 per-embedder seed ceiling (the 4th calibrated threshold: seed_max_distance) --------------
# The shipped seed ceiling (Settings.retrieval_seed_max_distance = 0.25) is embedder-specific: on a
# "hot" embedder a paraphrase lands FARTHER from its entity name, so 0.25 misses it and G1 degrades to
# the pre-G1 substring-only behavior. A brain calibrated for its embedder threads a looser ceiling in.


def test_nodes_for_chunks_per_brain_seed_ceiling(db_session):
    # A node at cosine DISTANCE 0.40 from the seed-chunk embedding: the shipped 0.25 ceiling misses it,
    # but a brain calibrated for a hot embedder (looser ceiling 0.50) seeds it. Explicit unit vectors
    # give an exact distance; the node name is deliberately NOT a substring of the chunk (vector-only).
    b = create_brain(db_session, name="B"); db_session.flush()
    node = Node(brain_id=b.id, name="Zephyr", type="thing", embedding=[0.6, 0.8])   # unit vector
    db_session.add(node); db_session.flush()
    chunk_text = "the widget spins quietly"                  # "zephyr" is NOT a substring
    chunk_emb = [1.0, 0.0]                                    # cosine_distance(chunk, node) = 1-0.6 = 0.40
    s = Settings(_env_file=None)

    ids_loose = nodes_for_chunks(db_session, [b.id], [chunk_text], chunk_embeddings=[chunk_emb],
                                 settings=s, seed_max_distance_by_brain={b.id: 0.50})
    assert node.id in ids_loose                              # calibrated looser ceiling seeds it

    # the shipped 0.25 default — via an explicit 0.25 map AND via omitting the param entirely — must be
    # byte-identical (both miss the 0.40-distance node), proving NULL-calibration brains are unchanged.
    ids_default = nodes_for_chunks(db_session, [b.id], [chunk_text], chunk_embeddings=[chunk_emb],
                                   settings=s, seed_max_distance_by_brain={b.id: 0.25})
    ids_omitted = nodes_for_chunks(db_session, [b.id], [chunk_text], chunk_embeddings=[chunk_emb],
                                   settings=s)
    assert node.id not in ids_default
    assert node.id not in ids_omitted
    assert ids_default == ids_omitted


def test_nodes_for_chunks_seed_ceiling_is_per_brain(db_session):
    # Two brains, same 0.40-distance geometry: only the brain with the looser ceiling in the map seeds
    # its node; the other stays on the 0.25 default. A per-brain map (not one global value) — so a
    # calibrated brain never loosens a co-queried Titan/NULL brain's seed step.
    b1 = create_brain(db_session, name="B1"); b2 = create_brain(db_session, name="B2")
    db_session.flush()
    n1 = Node(brain_id=b1.id, name="Zephyr", type="thing", embedding=[0.6, 0.8])
    n2 = Node(brain_id=b2.id, name="Quasar", type="thing", embedding=[0.6, 0.8])
    db_session.add_all([n1, n2]); db_session.flush()
    s = Settings(_env_file=None)
    ids = nodes_for_chunks(db_session, [b1.id, b2.id], ["the widget spins quietly"],
                           chunk_embeddings=[[1.0, 0.0]], settings=s,
                           seed_max_distance_by_brain={b1.id: 0.50})   # b2 absent → 0.25 default
    assert n1.id in ids
    assert n2.id not in ids


@pytest.mark.skipif(not _fastembed_available(), reason="needs the optional embedder-local extra")
def test_g1_seeds_synonym_node_on_bge_small_end_to_end(db_session):
    """FREE end-to-end ($0, local): on the bundled bge-small embedder a synonym-referenced entity's node
    (embedded name+summary, as reconcile does) sits ~0.43 from the seed chunk — BEYOND the shipped 0.25
    ceiling, so G1 is inert at the default (node_seed_recall = 0). A brain carrying bge-small's CALIBRATED
    seed_max_distance (~0.50) seeds it (node_seed_recall = 1). Driven through the real retrieve() path so
    the partition per-brain ceiling threading is exercised end-to-end, not just the nodes_for_chunks unit."""
    from stoa.calibration import _CALIBRATION_TABLE, resolve_brain_thresholds
    from stoa.providers.local_embedder import get_local_embedder
    from stoa.retrieval.pipeline import retrieve

    bge = get_local_embedder("local/bge-small-en-v1.5")

    class BgeLLM(FakeLLM):
        def embed(self, text: str):
            return bge.embed(text)

        def for_embedder(self, embed_model_id):
            return self

        @property
        def embedding_model_id(self) -> str:
            return "local/bge-small-en-v1.5"

    llm = BgeLLM(responses=["Project Helios targets 400 MWh [1]."])
    node_text = ("Project Helios Aurora Grid Systems flagship grid-scale energy program chartered to "
                 "deliver 400 MWh of dispatchable battery storage")
    chunk_text = "The offsite opened with a candid review of our flagship clean-energy program."
    assert "project helios" not in chunk_text.lower()        # synonym-referenced, NOT a substring

    def _build(brain):
        src = Source(brain_id=brain.id, title="offsite.md", storage_uri="mem://o")
        db_session.add(src); db_session.flush()
        db_session.add(Chunk(brain_id=brain.id, source_id=src.id, ordinal=0, text=chunk_text,
                             embedding=llm.embed(chunk_text)))
        node = Node(brain_id=brain.id, name="Project Helios", type="program",
                    summary="Aurora Grid Systems flagship grid-scale energy program", embedding=llm.embed(node_text))
        db_session.add(node); db_session.flush()
        return node

    cal_brain = create_brain(db_session, name="cal"); db_session.flush()
    cal_brain.embed_model_id = "local/bge-small-en-v1.5"
    cal_brain.calibrated_thresholds = dict(_CALIBRATION_TABLE["local/bge-small-en-v1.5"])
    db_session.flush()
    cal_node = _build(cal_brain)

    null_brain = create_brain(db_session, name="null"); db_session.flush()
    null_brain.embed_model_id = "local/bge-small-en-v1.5"     # NULL calibrated_thresholds → 0.25 default
    db_session.flush()
    null_node = _build(null_brain)

    s = Settings(_env_file=None)
    assert resolve_brain_thresholds(cal_brain, s)[3] > 0.25   # the calibrated ceiling is looser than 0.25

    r_cal = retrieve(session=db_session, settings=s, llm=llm, brain_ids=[cal_brain.id],
                     question=chunk_text)
    assert str(cal_node.id) in r_cal.trace.seed_node_ids      # node_seed_recall = 1.0 (calibrated)

    r_null = retrieve(session=db_session, settings=s, llm=llm, brain_ids=[null_brain.id],
                      question=chunk_text)
    assert str(null_node.id) not in r_null.trace.seed_node_ids  # node_seed_recall = 0.0 (0.25 default)


def test_expand_graph_node_order_is_deterministic(db_session):
    # The fixed-hop walk (PPR-off / fallback path) must return nodes in a STABLE order run-to-run
    # so the eval PPR-off arm reproduces the frozen baseline exactly (no set-iteration nondeterminism).
    b = create_brain(db_session, name="B"); db_session.flush()
    nodes = [Node(brain_id=b.id, name=f"N{i}", type="entity") for i in range(8)]
    db_session.add_all(nodes); db_session.flush()
    # star: N0 connected to N1..N7
    for i in range(1, 8):
        db_session.add(Edge(brain_id=b.id, src_node_id=nodes[0].id, dst_node_id=nodes[i].id, relation="r"))
    db_session.flush()

    order1 = [c.node_id for c in expand_graph(db_session, [b.id], [nodes[0].id], depth=1)]
    order2 = [c.node_id for c in expand_graph(db_session, [b.id], [nodes[0].id], depth=1)]
    assert order1 == order2                      # stable run-to-run
    assert order1 == sorted(order1)              # specifically: sorted by node_id string
