"""With NO overlay installed, every seam's default is inert (no-op/None) → the OSS
engine is byte-identical for solo AND team self-host. A regression tripwire: flipping any default
to active fails here."""
from stoa import db
from stoa.api import deps, spend
from stoa.auth import bootstrap
from stoa.eval.usage import UsageRecord
from stoa.retrieval import pipeline


def test_session_and_tenant_scope_hooks_default_none():
    assert db._on_session_open is None
    assert db._tenant_scope_hook is None


def test_llm_resolver_and_spend_gate_default_none():
    assert deps._llm_resolver is None
    assert spend._spend_gate is None


def test_identity_row_factory_defaults_to_builtin():
    assert bootstrap._identity_row_factory is bootstrap._default_identity_row


def test_synthesis_llm_resolver_defaults_none():
    assert pipeline._synthesis_llm_resolver is None


def test_usage_record_attribution_defaults_none():
    r = UsageRecord(task="chat")
    assert (r.tenant_id, r.brain_id, r.identity_id, r.model_id) == (None, None, None, None)


def test_retrieve_partitions_param_defaults_none():
    # The partition seam default is None → single-session byte-identical path.
    import inspect
    sig = inspect.signature(pipeline.retrieve)
    assert sig.parameters["partitions"].default is None
    sig2 = inspect.signature(pipeline.answer)
    assert sig2.parameters["partitions"].default is None
