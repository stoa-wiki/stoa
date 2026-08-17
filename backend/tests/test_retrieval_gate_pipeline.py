from stoa.config import Settings
from stoa.retrieval.pipeline import retrieve
from stoa.providers.llm import FakeLLM
from stoa.repository import create_brain
from stoa.models import Source, Chunk


def _brain_with_chunks(session):
    b = create_brain(session, name="B"); session.flush()
    src = Source(brain_id=b.id, title="doc", storage_uri="mem://d")
    session.add(src); session.flush()
    # Embed the chunks (deterministic FakeLLM hash) so the vector arm populates the candidate pool —
    # vector_search filters `embedding IS NOT NULL`, so an un-embedded chunk would leave non_empty
    # empty and the rerank block would fall to its "off" arm regardless of the gate.
    embed = FakeLLM(responses=[]).embed
    session.add_all([
        Chunk(brain_id=b.id, source_id=src.id, ordinal=0,
              text="Orion uses Aurora as its datastore",
              embedding=embed("Orion uses Aurora as its datastore")),
        Chunk(brain_id=b.id, source_id=src.id, ordinal=1,
              text="Helios uses DynamoDB",
              embedding=embed("Helios uses DynamoDB")),
    ])
    session.flush()
    return b


def test_gate_records_a_stage(db_session):
    b = _brain_with_chunks(db_session)
    r = retrieve(session=db_session, settings=Settings(_env_file=None),
                 llm=FakeLLM(responses=["x"]), brain_ids=[b.id], question="what does Orion use?")
    assert any(s.name == "gate" for s in r.trace.stages)


def test_gate_off_permits_everything_like_pre_84(db_session):
    # gate disabled -> all-permit -> graph_walk runs (ppr default-on now), reranker would run if set.
    b = _brain_with_chunks(db_session)
    r = retrieve(session=db_session, settings=Settings(_env_file=None, retrieval_gate=False),
                 llm=FakeLLM(responses=["x"]), brain_ids=[b.id], question='find "HEL-503"')
    gate_stage = next((s for s in r.trace.stages if s.name == "gate"), None)
    assert gate_stage is not None and ("off" in gate_stage.detail.lower() or "disabled" in gate_stage.detail.lower())


def test_gate_on_exact_term_suppresses_reranker_when_configured(db_session):
    # With a reranker configured + an exact-term query, the gate must suppress the rerank stage.
    b = _brain_with_chunks(db_session)
    s = Settings(_env_file=None)  # gate on
    r = retrieve(session=db_session, settings=s, llm=FakeLLM(responses=["x"]),
                 brain_ids=[b.id], question='what is "HEL-503"?', reranker_override="local/ms-marco-MiniLM-L-12-v2")
    rerank_stage = next((s for s in r.trace.stages if s.name == "rerank"), None)
    assert rerank_stage is not None and not rerank_stage.ran
    assert "gate" in rerank_stage.detail.lower() or "exact-term" in rerank_stage.detail.lower()


def test_gate_on_confident_query_suppresses_ppr(db_session):
    # HIGH cross-arm agreement (the vector AND lexical arms both top-rank the SAME chunks) => the gate
    # judges the query "confident" => PPR is suppressed at the retrieve() seam. This exercises the
    # gate->PPR path end-to-end: the agreement signal is DB/embedding-dependent (it reads the live
    # vector + lexical seed lists), the part the pure-function unit tests in test_retrieval_gate.py
    # cannot reach.
    #
    # Why this is DETERMINISTIC (no skip fallback needed): _brain_with_chunks holds exactly two chunks,
    # both containing the word "uses". (a) The vector arm returns both (only two exist, so both are in
    # the top-3); (b) a query carrying "uses" matches BOTH chunks lexically, so the lexical arm also
    # returns both in its top-3. Both (kind, ref_id) keys therefore appear in >=2 arms => agreement=2,
    # which meets gate_agreement_min (default 2) => "high confidence". FakeLLM.embed is a stable
    # SHA-256 hash and the lexical match is fixed, so this holds every run.
    b = _brain_with_chunks(db_session)
    r = retrieve(session=db_session, settings=Settings(_env_file=None),  # gate on, ppr default-on
                 llm=FakeLLM(responses=["x"]), brain_ids=[b.id],
                 question="Orion uses Aurora as its datastore")
    gate_stage = next(s for s in r.trace.stages if s.name == "gate")
    walk_stage = next(s for s in r.trace.stages if s.name == "graph_walk")
    # The gate must have judged the query confident...
    assert gate_stage.ran
    assert "high confidence" in gate_stage.detail.lower()
    # ...and that must have suppressed PPR at the retrieve() seam: the graph_walk stage records that it
    # was gate-skipped (it fell to the fixed-hop expand_graph branch, NOT the smart PPR walk).
    assert "gate skipped" in walk_stage.detail.lower()
    assert "ppr (" not in walk_stage.detail.lower()  # the smart-walk branch never ran
