"""Contextual Retrieval: build the document-situating context prepended to each chunk before
embedding + lexical indexing.

The text we FIND BY (embed_text = context + chunk) is not the text we RETURN (clean chunk text).
build_embed_text is the single source of truth for the embedded/indexed string — called by both the
ingest commit and the bundle importer, so an offline rebuild reproduces a byte-identical brain."""
from __future__ import annotations

from stoa.ingest.schemas import ChunkText
from stoa.providers.llm import LLMProvider


def build_context_block(*, doc_title: str, section: str, doc_description: str, blurb: str) -> str:
    """Assemble the cheap->expensive context layers, omitting any empty layer. Layers 1-2 are
    deterministic (rebuild-stable); the blurb is the LLM layer (may be "")."""
    parts = [p.strip() for p in (doc_title, section, doc_description, blurb) if p and p.strip()]
    return "\n".join(parts)


def build_embed_text(*, context_block: str, text: str) -> str:
    """The exact string embedded + lexically indexed. context_block == "" => just the clean text
    (a non-contextual chunk: existing brains, skipped/failed blurbs - fail-open)."""
    cb = (context_block or "").strip()
    return f"{cb}\n\n{text}" if cb else text


_SITUATE_INSTRUCTION = (
    "Here is a chunk from the document above:\n<chunk>\n{chunk}\n</chunk>\n\n"
    "Give a short, succinct context (one sentence, ~50-100 tokens) that situates this chunk within "
    "the overall document, to improve search retrieval. Answer ONLY with the context, nothing else."
)


def situate_chunks(llm: LLMProvider, *, document: str, chunks: list[ChunkText]) -> list[str]:
    """A situating blurb per chunk, generated against the full `document` (prompt-cached prefix via
    complete_cached). Returns one string per chunk, aligned by index.

    - Adaptive skip: a document of <=1 chunk IS its own context — return ["" ...] (or []), no LLM calls.
    - Fail-open: a per-chunk generation error yields "" for that chunk (degrade to deterministic
      context layers), never raises — a missing blurb must not fail the ingest."""
    if len(chunks) <= 1:
        return ["" for _ in chunks]
    blurbs: list[str] = []
    for ct in chunks:
        try:
            blurbs.append(llm.complete_cached(
                document=document, instruction=_SITUATE_INSTRUCTION.format(chunk=ct.text)).strip())
        except Exception:  # noqa: BLE001 — fail open to deterministic-context-only for this chunk
            blurbs.append("")
    return blurbs
