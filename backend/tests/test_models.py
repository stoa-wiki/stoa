from stoa.models import (
    Base, Brain, Source, Chunk, Node, Edge, Claim, Page, PageLink,
    MaintenanceJob, Event,
)


def test_all_tables_registered():
    tables = set(Base.metadata.tables.keys())
    assert {
        "brains", "sources", "chunks", "nodes", "edges", "claims",
        "pages", "page_links", "maintenance_jobs", "events",
    } <= tables


def test_brain_scoped_tables_have_brain_id():
    for model in (Source, Chunk, Node, Edge, Claim, Page, PageLink, MaintenanceJob, Event):
        assert "brain_id" in model.__table__.columns, f"{model.__name__} missing brain_id"


def test_embedding_columns_are_dimensionless():
    # Per-brain embedders mean the column can't pin a single dimension; pgvector stores any dim.
    assert Chunk.__table__.columns["embedding"].type.dim is None
    assert Node.__table__.columns["embedding"].type.dim is None
    assert Page.__table__.columns["embedding"].type.dim is None


def test_brain_has_pinned_embedder_columns():
    assert "embed_model_id" in Brain.__table__.columns
    assert "embed_dim" in Brain.__table__.columns


def test_history_timestamp_columns_exist():
    # Entity-level history needs creation timestamps on claims + edges, and a
    # supersede timestamp on claims, so each entity page can show when facts arrived.
    assert "created_at" in Claim.__table__.columns
    assert "superseded_at" in Claim.__table__.columns
    assert "created_at" in Edge.__table__.columns


def test_page_has_unique_brain_path_constraint():
    from stoa.models import Page
    uniques = [c for c in Page.__table__.constraints
               if c.__class__.__name__ == "UniqueConstraint"]
    cols = {tuple(sorted(col.name for col in u.columns)) for u in uniques}
    assert ("brain_id", "path") in cols


def test_instance_settings_table_registered_single_row_shape():
    from stoa.models import InstanceSettings
    cols = InstanceSettings.__table__.columns
    assert "id" in cols
    for c in ("llm_provider", "openai_api_key", "anthropic_api_key", "bedrock_api_key",
              "ollama_base_url", "aws_region",
              "model_describe", "model_extract", "model_reconcile", "model_chat", "model_embed"):
        assert c in cols, f"InstanceSettings missing {c}"


def test_brain_has_task_model_overrides():
    assert "task_model_overrides" in Brain.__table__.columns


def test_event_has_nullable_actor_id_no_fk():
    # The query-log Event stamps WHO acted (attribution on a shared brain). It is a PLAIN
    # nullable UUID — NOT a foreign key (mirrors api_tokens.brain_scope's deliberate not-a-FK stance:
    # a deleted identity must not cascade/block a historical log row). NULL = none-mode/legacy.
    col = Event.__table__.c.actor_id
    assert col.nullable is True
    assert not col.foreign_keys   # plain UUID, NOT a FK
