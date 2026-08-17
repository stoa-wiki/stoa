from stoa.config import Settings
from stoa.retrieval.pipeline import retrieve
from stoa.providers.llm import FakeLLM
from stoa.repository import create_brain
from stoa.models import Source, Chunk, Node, Edge, Claim

# The query text == the dana-doc chunk text, so FakeLLM's deterministic hash embedding gives that
# chunk cosine-distance 0 (guaranteed rank-1 seed). With retrieval_seed_k=1 the orion-spec chunk
# then sits in the WIDE candidate pool but BELOW seed_k — so only PPR's graph bridge can pull it
# into the cited seeds. Crucially the seed chunk names ONLY "Dana Okafor" (NOT "Orion"): node
# seeding is name-substring (nodes_for_chunks), so "Orion" is reached PURELY via PPR diffusion
# across the Dana -leads-> Orion edge — a genuinely NEW bridge node carrying the orion-spec claim.
# That's the exact bridge slice PPR targets, and it lets us assert the promotion fired via the
# graph (note "via graph"), not as a node already named in the seed chunk.
QUERY = "Dana Okafor is the engineering lead"


def _seed_bridge_brain(session):
    b = create_brain(session, name="B"); session.flush()
    # Source requires storage_uri (NOT NULL); no raw_uri/mime columns (see models.py).
    dana_doc = Source(brain_id=b.id, title="dana-doc", storage_uri="mem://d")
    spec = Source(brain_id=b.id, title="orion-spec", storage_uri="mem://s")
    session.add_all([dana_doc, spec]); session.flush()
    # chunks: the Dana chunk is the obvious seed; the Orion-spec chunk is the bridge target.
    # vector_search filters `embedding IS NOT NULL`, so embed both (deterministic FakeLLM hash) to
    # populate the WIDE candidate pool. The dana chunk == QUERY -> distance 0 -> the only seed (k=1).
    embed = FakeLLM(responses=[]).embed
    session.add_all([
        Chunk(brain_id=b.id, source_id=dana_doc.id, ordinal=0, text=QUERY, embedding=embed(QUERY)),
        Chunk(brain_id=b.id, source_id=spec.id, ordinal=0,
              text="Orion uses Aurora as its system of record",
              embedding=embed("Orion uses Aurora as its system of record")),
    ])
    dana = Node(brain_id=b.id, name="Dana Okafor"); orion = Node(brain_id=b.id, name="Orion")
    session.add_all([dana, orion]); session.flush()
    session.add(Edge(brain_id=b.id, src_node_id=dana.id, dst_node_id=orion.id, relation="leads"))
    session.add(Claim(brain_id=b.id, node_id=orion.id, text="Orion uses Aurora",
                      source_id=spec.id, status="active"))
    session.flush()
    return b


def test_ppr_off_matches_todays_graph_walk(db_session):
    b = _seed_bridge_brain(db_session)
    r = retrieve(session=db_session,
                 settings=Settings(_env_file=None, retrieval_ppr=False, retrieval_seed_k=1),
                 llm=FakeLLM(responses=["x"]), brain_ids=[b.id], question=QUERY)
    walk_stage = next(s for s in r.trace.stages if s.name == "graph_walk")
    assert walk_stage.detail.startswith("depth=")          # today's fixed-hop label, unchanged
    # off path never promotes: orion-spec stays below seed_k, so it is NOT a cited seed source.
    titles = {sc.source_title for sc in r.trace.seed_chunk_texts}
    assert titles == {"dana-doc"}


def test_ppr_on_promotes_bridge_source_into_seed_sources(db_session):
    b = _seed_bridge_brain(db_session)
    r = retrieve(session=db_session,
                 settings=Settings(_env_file=None, retrieval_ppr=True, retrieval_gate=False, retrieval_seed_k=1),
                 llm=FakeLLM(responses=["x"]), brain_ids=[b.id], question=QUERY)
    walk_stage = next(s for s in r.trace.stages if s.name == "graph_walk")
    assert walk_stage.detail.startswith("ppr (")
    # the orion-spec bridge source is now among the (rank-ordered) seed sources -> citable + counted
    titles = {sc.source_title for sc in r.trace.seed_chunk_texts}
    # additive merge: the promoted bridge source is ADDED, the original seed is NOT replaced
    assert {"dana-doc", "orion-spec"} <= titles
    # ...and it arrived via the graph bridge (the additive promotion), not as a natural seed.
    assert "via graph" in r.retrieval_note
