"""The DETERMINISTIC faithfulness gate — a hallucination detector, NEVER an LLM
self-judge. Given the exact verbatim quote the extractor copied from a chunk, locate it in
the source chunk text:

  (a) exact substring match anywhere in a chunk → store the EXACT PHRASE span (verified);
  (b) if exact fails, a normalized/whitespace/case-tolerant FUZZY locate → store the CONTAINING
      SENTENCE span (fork #6, owner-locked: exact phrase, else the containing sentence when the
      locate is fuzzy) (verified);
  (c) if it cannot be located at all → NOT verified — a likely fabrication. The caller flags the
      claim (source_verified=False) and routes it to review; it is NEVER silently dropped (it may be
      a real fact the locator missed) and NEVER silently trusted.

Pure function of (quote, chunks): no DB session, no LLM, no storage — so it is trivially unit-testable
and its verdict is reproducible."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from stoa.ingest.schemas import ChunkText

# Sentence terminators for the fuzzy "containing sentence" fallback. A newline also ends a sentence
# (list items / headings), so a fuzzy match on a line without terminal punctuation still bounds to a
# single line rather than swallowing the whole chunk.
_TERMINATORS = frozenset(".!?\n")


@dataclass
class QuoteLocation:
    """The faithfulness verdict for one claim's quote. `verified` True ⇒ the quote was located
    (exact or fuzzy) and (ordinal, start, end) point at its span within that chunk's `text`;
    `verified` False ⇒ the quote could not be located (ordinal/start/end stay None) → the caller
    flags the claim + routes it to review."""
    verified: bool
    ordinal: int | None = None
    start: int | None = None
    end: int | None = None


def locate_quote(quote: str, chunks: Sequence[ChunkText]) -> QuoteLocation:
    """Locate `quote` in `chunks` deterministically (exact → fuzzy → flag). Chunks are searched in
    the given order, so the lowest-ordinal chunk containing the quote wins (stable/deterministic)."""
    if not quote or not quote.strip():
        return QuoteLocation(verified=False)

    # (a) exact substring — the precise phrase span.
    for ct in chunks:
        idx = ct.text.find(quote)
        if idx >= 0:
            return QuoteLocation(verified=True, ordinal=ct.ordinal,
                                 start=idx, end=idx + len(quote))

    # (b) fuzzy (whitespace/case-tolerant) — the containing sentence span.
    for ct in chunks:
        span = _fuzzy_sentence_span(quote, ct.text)
        if span is not None:
            return QuoteLocation(verified=True, ordinal=ct.ordinal,
                                 start=span[0], end=span[1])

    # (c) unlocatable → likely fabrication → flag (never dropped, never trusted).
    return QuoteLocation(verified=False)


def _normalize(s: str) -> str:
    """Lowercase + collapse every whitespace run to a single space (leading/trailing stripped) — the
    canonical form both sides of the fuzzy compare are reduced to."""
    return " ".join(s.split()).lower()


def _normalize_with_map(s: str) -> tuple[str, list[int]]:
    """Return `(_normalize(s), idx_map)` where idx_map[i] is the ORIGINAL index in `s` of the i-th
    normalized character, so a match position in the normalized string maps back to a real offset in
    the original text. A collapsed inter-token space is emitted just before the following non-space
    char and mapped to that char's index (keeping idx_map monotonic); since the normalized QUOTE
    never has a leading/trailing space, a match never begins or ends on such a synthetic space."""
    chars: list[str] = []
    idx_map: list[int] = []
    prev_ws = True  # treat the start as preceded by whitespace → skip any leading whitespace
    for i, ch in enumerate(s):
        if ch.isspace():
            prev_ws = True
            continue
        if prev_ws and chars:
            chars.append(" ")
            idx_map.append(i)
        chars.append(ch.lower())
        idx_map.append(i)
        prev_ws = False
    return "".join(chars), idx_map


def _fuzzy_sentence_span(quote: str, text: str) -> tuple[int, int] | None:
    """Whitespace/case-insensitive locate of `quote` in `text`; on a hit, return the span of the
    CONTAINING SENTENCE in the ORIGINAL text (fork #6 granularity). None when not found."""
    norm_quote = _normalize(quote)
    if not norm_quote:
        return None
    norm_text, idx_map = _normalize_with_map(text)
    pos = norm_text.find(norm_quote)
    if pos < 0:
        return None
    orig_start = idx_map[pos]
    orig_end = idx_map[pos + len(norm_quote) - 1] + 1  # exclusive, past the last matched char
    return _containing_sentence(text, orig_start, orig_end)


def _containing_sentence(text: str, start: int, end: int) -> tuple[int, int]:
    """Expand [start, end) outward to the enclosing sentence in `text`: back to just after the prior
    terminator (skipping leading whitespace), forward through the next terminator (inclusive), with
    trailing whitespace trimmed."""
    s = start
    while s > 0 and text[s - 1] not in _TERMINATORS:
        s -= 1
    while s < len(text) and text[s].isspace():
        s += 1
    e = max(end, s)
    while e < len(text) and text[e - 1] not in _TERMINATORS:
        e += 1
    while e > s and text[e - 1].isspace():
        e -= 1
    return s, e
