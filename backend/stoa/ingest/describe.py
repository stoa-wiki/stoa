from __future__ import annotations

import logging
from dataclasses import dataclass

from stoa.ingest.genre import Genre, sniff_genre
from stoa.providers.llm import LLMProvider

log = logging.getLogger(__name__)

_VALID_GENRES = {g.value for g in Genre}

_DESCRIBE_PROMPT = """Describe this document for someone browsing a knowledge base.

Return:
- "description": exactly one short sentence (max ~25 words) saying what this document is. No preamble, no quotes.
- "genre": the single best-fitting kind, chosen ONLY from: {genres}.

This knowledge base is about: {brain_description}
{known_entities_block}Filename: {filename}
{genre_hint}
--- DOCUMENT (start) ---
{text}
--- END ---"""

_DESCRIBE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "description": {"type": "string"},
        "genre": {"type": "string", "enum": sorted(_VALID_GENRES)},
    },
    "required": ["description", "genre"],
}


@dataclass
class DescribeResult:
    description: str
    genre: str


def _describe_entities_block(known_entities: list[str] | None) -> str:
    if not known_entities:
        return ""
    return ("Entities already in this knowledge base (mention if relevant): "
            f"{', '.join(known_entities)}\n")


def _genre_hint(sniffed: str) -> str:
    return f"Structural signals suggest the genre may be: {sniffed} (confirm or correct).\n" if sniffed else ""


def build_describe_prompt(markdown: str, *, brain_description: str, known_entities: list[str] | None,
                          filename: str, max_chars: int, sniffed_genre: str = "") -> str:
    return _DESCRIBE_PROMPT.format(
        genres=", ".join(sorted(_VALID_GENRES)),
        brain_description=brain_description or "(no description)",
        known_entities_block=_describe_entities_block(known_entities),
        filename=filename or "(unnamed)",
        genre_hint=_genre_hint(sniffed_genre),
        text=markdown[:max_chars],
    )


def _coerce_genre(raw: str, fallback: str) -> str:
    g = (raw or "").strip().lower()
    if g in _VALID_GENRES:
        return g
    return fallback or Genre.OTHER.value


def describe_source(llm: LLMProvider, markdown: str, *, brain_description: str,
                    known_entities: list[str] | None, filename: str,
                    max_chars: int = 4000) -> DescribeResult:
    """One-line description + an inferred genre, in a single structured call. The genre is a soft
    hint into extraction. Fail-open: if the structured call fails (e.g. a weak local model with
    no tool-calling), fall back to a plain one-liner + the deterministic sniff (or 'other')."""
    sniffed = sniff_genre(markdown, filename)
    prompt = build_describe_prompt(markdown, brain_description=brain_description,
                                   known_entities=known_entities, filename=filename,
                                   max_chars=max_chars, sniffed_genre=sniffed)
    try:
        data = llm.complete_structured(prompt, schema=_DESCRIBE_SCHEMA, tool_name="describe_document")
        description = " ".join(str(data.get("description", "")).split())
        genre = _coerce_genre(str(data.get("genre", "")), sniffed)
        if not description:
            raise ValueError("structured describe returned an empty description")
        return DescribeResult(description=description, genre=genre)
    except Exception as exc:  # noqa: BLE001 — fail open; DESCRIBE must never fail ingestion over genre
        log.warning("DESCRIBE structured call degraded (%s); falling back to text completion + sniff", exc)
        text = " ".join(llm.complete(prompt).split())
        return DescribeResult(description=text, genre=sniffed or Genre.OTHER.value)
