"""The engine-owned token-based usage feed: the `usage_events` model + `units_for`.

`usage_events` is now defined in the OSS engine (token-based, with an inert `tenant_id` column like
`brains`/`sources`). The managed edition walls this SAME table (Tier-3) BY NAME — the before_flush
stamper + the live-DB derivation key on `__tablename__`/the `tenant_id` column, never on the module —
so the model can live in the engine without weakening the tenant wall (proven by the managed isolation
suite). These tests pin the model shape + `units_for` (the human-unit increment)."""
import uuid
from datetime import datetime

from stoa.eval.usage import UsageRecord
from stoa.usage_models import UsageEvent, units_for


def test_usage_event_tablename_and_columns():
    assert UsageEvent.__tablename__ == "usage_events"
    cols = set(UsageEvent.__table__.columns.keys())
    assert {
        "id", "tenant_id", "brain_id", "identity_id", "task",
        "input_tokens", "output_tokens", "model_id", "units", "created_at",
    } <= cols
    # tenant_id is NULLABLE (inert in OSS; the Tier-3 discriminator in managed).
    assert UsageEvent.__table__.columns["tenant_id"].nullable is True


def test_usage_event_registered_on_engine_base():
    # It must be on the SHARED engine Base.metadata (not a separate managed metadata) so create_all
    # builds it and the managed live-DB Tier-3 derivation sees it on one metadata.
    from stoa.models import Base
    assert "usage_events" in Base.metadata.tables


def test_units_for_chat_is_one():
    assert units_for(UsageRecord(task="chat", input_tokens=1000, output_tokens=200)) == 1


def test_units_for_rerank_is_doc_count():
    # The reranker seam sets input_tokens = len(docs) for a rerank record; units mirrors that natural cost driver.
    assert units_for(UsageRecord(task="rerank", input_tokens=7)) == 7


def test_units_for_other_stage_is_zero():
    assert units_for(UsageRecord(task="embed", input_tokens=500)) == 0
    assert units_for(UsageRecord(task="extract", input_tokens=500, output_tokens=100)) == 0


def test_create_all_builds_usage_events_and_row_round_trips(db_session):
    # The engine's create_all (db_session fixture) builds usage_events; a row round-trips. tenant_id is
    # inert (None) in OSS — never dropped (that IS the OSS usage).
    row = UsageEvent(id=uuid.uuid4(), task="chat", input_tokens=1200, output_tokens=300,
                     model_id="openai/gpt-4o", units=1)
    db_session.add(row)
    db_session.commit()
    got = db_session.query(UsageEvent).one()
    assert got.tenant_id is None
    assert got.task == "chat"
    assert got.units == 1
    assert got.model_id == "openai/gpt-4o"
    assert isinstance(got.created_at, datetime)
