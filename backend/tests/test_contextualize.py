from stoa.ingest.schemas import ChunkText
from stoa.ingest.contextualize import build_context_block, build_embed_text


def test_chunktext_has_section_and_context_defaults():
    ct = ChunkText(text="body", ordinal=0)
    assert ct.section == ""
    assert ct.context == ""
    ct2 = ChunkText(text="body", ordinal=1, section="Intro ▸ Goals", context="situating blurb")
    assert ct2.section == "Intro ▸ Goals"
    assert ct2.context == "situating blurb"


def test_build_context_block_layers_present_and_skips_empty():
    block = build_context_block(doc_title="Re: Globex", section="Access ▸ Regions",
                                doc_description="A meeting about model access.",
                                blurb="Discusses which regions Globex needs.")
    assert "Re: Globex" in block
    assert "Access ▸ Regions" in block
    assert "A meeting about model access." in block
    assert "Discusses which regions" in block
    # empty layers are omitted, not rendered as blank lines
    sparse = build_context_block(doc_title="T", section="", doc_description="", blurb="")
    assert "T" in sparse
    assert "\n\n\n" not in sparse


def test_build_embed_text_prefixes_context_then_clean_text():
    et = build_embed_text(context_block="CTX", text="the body")
    assert et == "CTX\n\nthe body"
    # no context -> just the body (fail-open / non-contextual chunk)
    assert build_embed_text(context_block="", text="the body") == "the body"


from stoa.ingest.contextualize import situate_chunks
from stoa.providers.llm import FakeLLM


def test_situate_chunks_skips_single_chunk_doc():
    llm = FakeLLM(responses=[])
    chunks = [ChunkText(text="only chunk", ordinal=0)]
    assert situate_chunks(llm, document="doc", chunks=chunks) == [""]


def test_situate_chunks_skips_empty():
    assert situate_chunks(FakeLLM(responses=[]), document="doc", chunks=[]) == []


def test_situate_chunks_blurbs_each_chunk():
    llm = FakeLLM(responses=[])
    chunks = [ChunkText(text="a", ordinal=0), ChunkText(text="b", ordinal=1)]
    out = situate_chunks(llm, document="DOC", chunks=chunks)
    assert len(out) == 2 and all(o.startswith("[ctx]") for o in out)


def test_situate_chunks_fail_open_on_error():
    class Boom(FakeLLM):
        def complete_cached(self, *, document, instruction):
            raise RuntimeError("provider down")
    chunks = [ChunkText(text="a", ordinal=0), ChunkText(text="b", ordinal=1)]
    out = situate_chunks(Boom(responses=[]), document="DOC", chunks=chunks)
    assert out == ["", ""]   # degraded, not raised
