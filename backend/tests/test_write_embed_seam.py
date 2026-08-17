"""The INERT engine write-embed seam: record_answer's file-back embed can run on a DISTINCT
provider from the synthesis `llm`, resolved via `resolve_write_embed_llm`.

WHY (managed context, documented for legibility): record_answer files the answer back as a Page and
EMBEDS it via BrainEmbedder(llm, brain), where `llm` is the REQUESTER's synthesis provider. On a SHARED
brain the write is already tenant_scoped to the OWNER (the write-tenant resolver), but the embed COMPUTE
still bills the ASKER's key — even though the write lands in the owner's brain. A brain's
writes run on its OWNER's key. This seam adds an OPTIONAL `embed_llm` to record_answer (embed uses
`embed_llm or llm`) + a resolver seam so a deployment layer can supply the OWNER's provider.

These tests pin the INERT default: `embed_llm=None` embeds via `llm` (byte-identical), and
`resolve_write_embed_llm` with no resolver installed returns the passed `default_llm`.
"""
from __future__ import annotations

import pytest

from stoa.providers.llm import FakeLLM
from stoa.repository import create_brain
from stoa.retrieval.pipeline import (
    record_answer,
    resolve_write_embed_llm,
    set_write_embed_resolver,
)


class _SpyLLM(FakeLLM):
    """A FakeLLM that records whether IT (this instance) performed the file-back embed — so a test can
    prove WHICH provider embedded the filed page."""

    def __init__(self, tag: str):
        super().__init__(responses=[""])
        self.tag = tag
        self.embed_calls: list[str] = []

    def embed(self, text: str):
        self.embed_calls.append(text)
        return super().embed(text)


@pytest.fixture(autouse=True)
def _clear_resolver():
    """No write-embed resolver installed is the OSS default; guarantee it before + after each test."""
    set_write_embed_resolver(None)
    try:
        yield
    finally:
        set_write_embed_resolver(None)


# ---------------------------------------------------------------------------------------------------
# record_answer(embed_llm=...) — default None embeds via `llm` (byte-identical); a value uses it.
# ---------------------------------------------------------------------------------------------------

def test_record_answer_embed_llm_none_uses_the_synthesis_llm(db_session):
    """embed_llm=None (the OSS default) → the file-back embed runs on `llm` — byte-identical to before."""
    brain = create_brain(db_session, name="B"); db_session.flush()
    synth = _SpyLLM("synth")

    record_answer(session=db_session, brain_ids=[brain.id], question="q?", text="full answer",
                  file_back=True, file_back_title="T", llm=synth, embed_llm=None)
    db_session.flush()

    assert synth.embed_calls, "with embed_llm=None the file-back embed must run on the synthesis llm"


def test_record_answer_embed_llm_value_uses_that_provider(db_session):
    """embed_llm=X → the file-back embed runs on X (the OWNER's provider), NOT the synthesis `llm`."""
    brain = create_brain(db_session, name="B"); db_session.flush()
    synth = _SpyLLM("synth")
    owner = _SpyLLM("owner")

    record_answer(session=db_session, brain_ids=[brain.id], question="q?", text="full answer",
                  file_back=True, file_back_title="T", llm=synth, embed_llm=owner)
    db_session.flush()

    assert owner.embed_calls, "the file-back embed must run on the supplied embed_llm (the owner's key)"
    assert not synth.embed_calls, "the synthesis llm must NOT embed the filed page when embed_llm is set"


def test_record_answer_embed_llm_not_used_when_no_file_back(db_session):
    """No file-back → no embed at all (embed_llm is irrelevant): only the query Event is logged."""
    brain = create_brain(db_session, name="B"); db_session.flush()
    synth = _SpyLLM("synth")
    owner = _SpyLLM("owner")

    record_answer(session=db_session, brain_ids=[brain.id], question="q?", text="ans",
                  file_back=False, file_back_title="", llm=synth, embed_llm=owner)
    db_session.flush()

    assert not owner.embed_calls and not synth.embed_calls, "no embed without file_back"


# ---------------------------------------------------------------------------------------------------
# resolve_write_embed_llm — default returns the passed default_llm; an installed resolver overrides.
# ---------------------------------------------------------------------------------------------------

def test_resolve_write_embed_llm_default_returns_default_llm(db_session):
    """No resolver installed (OSS) → resolve_write_embed_llm returns the passed default_llm verbatim —
    so answer() threads the SAME provider it uses today (byte-identical)."""
    brain = create_brain(db_session, name="B"); db_session.flush()
    default = _SpyLLM("default")
    out = resolve_write_embed_llm(db_session, [brain.id], default)
    assert out is default


def test_resolve_write_embed_llm_installed_resolver_wins(db_session):
    """An installed resolver answers "whose key embeds the write" — it receives (session, brain_ids,
    default_llm) and its return is used."""
    brain = create_brain(db_session, name="B"); db_session.flush()
    default = _SpyLLM("default")
    owner = _SpyLLM("owner")
    seen = {}

    def _resolver(session, brain_ids, default_llm):
        seen["args"] = (session, list(brain_ids), default_llm)
        return owner

    set_write_embed_resolver(_resolver)
    out = resolve_write_embed_llm(db_session, [brain.id], default)
    assert out is owner
    assert seen["args"] == (db_session, [brain.id], default), \
        "the resolver gets (session, brain_ids, default_llm)"

    set_write_embed_resolver(None)
    assert resolve_write_embed_llm(db_session, [brain.id], default) is default  # cleared → default


# ---------------------------------------------------------------------------------------------------
# answer() threads the resolved embed_llm into record_answer — end-to-end (default = byte-identical).
# ---------------------------------------------------------------------------------------------------

def test_answer_threads_resolved_embed_llm_into_file_back(db_session, tmp_path):
    """answer() must compute embed_llm = resolve_write_embed_llm(...) and pass it into record_answer, so
    an installed resolver's provider embeds the filed page — WITHOUT changing which provider synthesizes.
    Proven with a resolver returning a spy owner-provider; the file-back embed lands on the owner spy."""
    from stoa.config import Settings
    from stoa.retrieval.pipeline import answer

    brain = create_brain(db_session, name="B"); db_session.flush()
    synth = FakeLLM(responses=["synthesized answer [1]."])
    owner = _SpyLLM("owner")
    set_write_embed_resolver(lambda session, brain_ids, default_llm: owner)

    answer(session=db_session, settings=Settings(_env_file=None, storage_fs_root=str(tmp_path)),
           llm=synth, brain_ids=[brain.id], question="summary?", file_back=True,
           file_back_title="Summary")
    db_session.flush()

    assert owner.embed_calls, "answer() must thread the resolved embed_llm (owner) into the file-back embed"


def test_answer_does_not_resolve_write_embed_when_no_file_back(db_session, tmp_path):
    """Red-team efficiency/fail-loud fix: answer() must NOT call the (possibly vault-backed, possibly
    RAISING) write-embed resolver on a NON-file-back write — record_answer never uses embed_llm then. A
    resolver that BLOWS UP if consulted proves the gate: a read-only ask must complete untouched."""
    from stoa.config import Settings
    from stoa.retrieval.pipeline import answer

    brain = create_brain(db_session, name="B"); db_session.flush()
    synth = FakeLLM(responses=["synthesized answer [1]."])

    def _must_not_be_called(session, brain_ids, default_llm):
        raise AssertionError("resolve_write_embed_llm must NOT run on a non-file-back write")

    set_write_embed_resolver(_must_not_be_called)
    # file_back defaults False → the resolver must never be consulted → no raise.
    out = answer(session=db_session, settings=Settings(_env_file=None, storage_fs_root=str(tmp_path)),
                 llm=synth, brain_ids=[brain.id], question="just reading?")
    db_session.flush()
    assert out.text  # the read-only ask completed normally
