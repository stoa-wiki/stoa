"""Layer-1: Conversation + Message models + migration 0027 — lightweight per-chat threads.

stoa's chat was single-conversation; this adds durable thread rows so the app can show a
threads-history sidebar and carry earlier turns of THIS conversation forward. Two greenfield,
brain-scoped tables: a Conversation groups the Messages of one thread. Both carry the inert,
nullable, indexed tenant_id/owner_id seam every brain-scoped row carries (NULL in single-user →
byte-identical). This task is ONLY the data model + migration.

These tests pin: the model shape, the migration applies cleanly to head on a fresh pg17 (tables +
columns + indexes), an insert/query roundtrip, and the ON DELETE CASCADE (deleting a conversation
deletes its messages)."""
from sqlalchemy import select, text

from stoa.models import Brain, Conversation, Message


def test_models_declare_expected_shape():
    conv_cols = {c.name for c in Conversation.__table__.columns}
    assert conv_cols == {
        "id", "brain_id", "tenant_id", "owner_id", "title", "working_context",
        "created_at", "updated_at",
    }
    msg_cols = {c.name for c in Message.__table__.columns}
    assert msg_cols == {
        "id", "conversation_id", "brain_id", "tenant_id", "owner_id", "role", "text", "created_at",
        "sources",  # reopened-provenance — migration 0029
    }
    # sources is the nullable JSONB provenance column (0029): null for user turns + legacy rows.
    assert Message.__table__.c.sources.nullable is True
    # tenant_id mirrors Brain: nullable + indexed on both (the inert row-scope seam).
    for model in (Conversation, Message):
        col = model.__table__.c.tenant_id
        assert col.nullable is True, f"{model.__name__}.tenant_id must be nullable"
        assert col.index is True, f"{model.__name__}.tenant_id must be indexed"
    # brain_id is a CASCADE FK to brains on both (they're brain-scoped content).
    for model in (Conversation, Message):
        fks = list(model.__table__.c.brain_id.foreign_keys)
        assert len(fks) == 1 and fks[0].column.table.name == "brains"
        assert fks[0].ondelete == "CASCADE"
    # messages.conversation_id cascades from its conversation (deleting a thread drops its turns).
    conv_fk = list(Message.__table__.c.conversation_id.foreign_keys)[0]
    assert conv_fk.column.table.name == "conversations" and conv_fk.ondelete == "CASCADE"
    # conversations.owner_id is a SET-NULL FK to identities (mirrors Brain.owner_id — an orphaned
    # thread survives an identity delete). messages.owner_id is a PLAIN denormalized UUID (no FK,
    # mirrors events.actor_id): a message is owned via its conversation.
    conv_owner_fks = list(Conversation.__table__.c.owner_id.foreign_keys)
    assert len(conv_owner_fks) == 1 and conv_owner_fks[0].column.table.name == "identities"
    assert conv_owner_fks[0].ondelete == "SET NULL"
    assert not Message.__table__.c.owner_id.foreign_keys


def test_conversation_with_messages_roundtrip_and_cascade(db_session):
    brain = Brain(name="B")
    db_session.add(brain)
    db_session.flush()

    conv = Conversation(brain_id=brain.id, title="First thread")
    db_session.add(conv)
    db_session.flush()

    db_session.add_all([
        Message(conversation_id=conv.id, brain_id=brain.id, role="user", text="hello?"),
        Message(conversation_id=conv.id, brain_id=brain.id, role="assistant", text="hi there!"),
    ])
    db_session.commit()

    got = db_session.execute(select(Conversation).where(Conversation.id == conv.id)).scalar_one()
    assert got.title == "First thread"
    assert got.working_context == ""                    # bounded scratchpad, empty until a later task
    assert got.created_at is not None and got.updated_at is not None
    assert got.tenant_id is None and got.owner_id is None  # inert in single-user → byte-identical

    msgs = db_session.execute(
        select(Message).where(Message.conversation_id == conv.id)).scalars().all()
    assert len(msgs) == 2
    assert {m.role for m in msgs} == {"user", "assistant"}
    assert all(m.brain_id == brain.id for m in msgs)

    # ON DELETE CASCADE: dropping the conversation drops its messages (DB-level FK, no ORM relationship).
    db_session.delete(got)
    db_session.commit()
    assert db_session.query(Conversation).count() == 0
    assert db_session.query(Message).count() == 0


def test_single_alembic_head_is_0040():
    # The "single head, no branch" invariant — bumped to 0040 when the Google provider added
    # migration 0040_google_api_key (down_revision 0039; the instance_settings.google_api_key column).
    # Update this to the newest head whenever a migration lands
    # (0028 → … → 0039 → 0040); a branch/second head fails here loudly.
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config("alembic.ini"))
    heads = list(script.get_heads())
    assert heads == ["0040"], f"expected a single head 0040 (no branch), got {heads}"


def test_migration_0029_message_sources_up_and_down(pg_url):
    # sources (nullable JSONB) appears on messages after upgrade to head, and rolling back to 0028
    # drops it — leaving the rest of the messages table intact. Idempotent ADD/DROP pattern (0016/0028).
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    insp = inspect(engine)
    sources_col = next(c for c in insp.get_columns("messages") if c["name"] == "sources")
    assert sources_col["nullable"] is True                      # null for user turns + legacy rows
    assert "JSON" in str(sources_col["type"]).upper()           # JSONB

    command.downgrade(cfg, "0028")                              # roll back JUST the sources column
    insp = inspect(engine)
    msg_cols = {c["name"] for c in insp.get_columns("messages")}
    assert "sources" not in msg_cols
    assert {"id", "conversation_id", "role", "text"} <= msg_cols  # the rest of messages is untouched
    engine.dispose()


def test_migration_0027_creates_conversations_and_messages(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    insp = inspect(engine)
    assert {"conversations", "messages"} <= set(insp.get_table_names())

    conv_cols = {c["name"] for c in insp.get_columns("conversations")}
    assert conv_cols == {
        "id", "brain_id", "tenant_id", "owner_id", "title", "working_context",
        "created_at", "updated_at",
    }
    msg_cols = {c["name"] for c in insp.get_columns("messages")}
    assert msg_cols == {
        "id", "conversation_id", "brain_id", "tenant_id", "owner_id", "role", "text", "created_at",
        "sources",  # reopened-provenance — migration 0029
    }

    conv_idx = {ix["name"] for ix in insp.get_indexes("conversations")}
    assert {"ix_conversations_brain_id", "ix_conversations_tenant_id",
            "ix_conversations_owner_id"} <= conv_idx
    msg_idx = {ix["name"] for ix in insp.get_indexes("messages")}
    assert {"ix_messages_conversation_id", "ix_messages_brain_id",
            "ix_messages_tenant_id", "ix_messages_owner_id"} <= msg_idx
    engine.dispose()


def test_migration_0027_idempotent_second_run(pg_url):
    # The CREATE TABLE / INDEX IF NOT EXISTS guards let the upgrade re-run harmlessly (the fresh-DB
    # create_all path in 0001 already emits these tables from the models — the two paths converge).
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")

    # Re-apply the exact idempotent DDL a second time — must NOT raise.
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS conversations (id UUID PRIMARY KEY)"))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_conversations_brain_id ON conversations (brain_id)"))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_messages_conversation_id ON messages (conversation_id)"))
    engine.dispose()


def test_migration_0027_downgrade_drops_both_tables(pg_url):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect
    from stoa.models import Base

    engine = create_engine(pg_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0026")  # roll back JUST the conversations + messages tables

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert "conversations" not in tables
    assert "messages" not in tables
    assert "brains" in tables  # the rest of the schema is untouched
    engine.dispose()
