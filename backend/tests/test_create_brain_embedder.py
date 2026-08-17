"""A new brain inherits + pins the instance-default embedder at creation."""
from stoa.config import Settings
from stoa.providers.models import default_embedder
from stoa.repository import create_brain


def test_create_brain_stamps_provided_embedder(db_session):
    brain = create_brain(db_session, name="b",
                         embed_model_id="bedrock/amazon.titan-embed-text-v2:0", embed_dim=1024)
    db_session.flush()
    assert brain.embed_model_id == "bedrock/amazon.titan-embed-text-v2:0"
    assert brain.embed_dim == 1024


def test_create_brain_defaults_embedder_empty_when_unspecified(db_session):
    # Back-compat: callers that don't pass an embedder get the empty/unstamped state (lazy stamp).
    brain = create_brain(db_session, name="b")
    db_session.flush()
    assert brain.embed_model_id == ""
    assert brain.embed_dim is None


def test_default_embedder_feeds_create_brain(db_session):
    model, dim = default_embedder(Settings(_env_file=None, llm_provider="bedrock"))
    brain = create_brain(db_session, name="b", embed_model_id=model, embed_dim=dim)
    db_session.flush()
    assert brain.embed_model_id == "bedrock/amazon.titan-embed-text-v2:0"
    assert brain.embed_dim == 1024
