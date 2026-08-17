"""Content-aware ingestion: the document-genre vocabulary, the extraction-prompt guidance
per genre, and a free deterministic structural sniffer.

Pure module — no LLM, no DB, no network. The genre is a SOFT hint into extraction: a wrong label
costs only a sentence of guidance, never a broken path (genre classification tops out ~80% even for
dedicated models, so we never hard-branch on it). The vocabulary is aligned to the eval harness's
`content_type` axis (eval/fixtures.py) so genres map 1:1 to the per-content-type buckets."""
from __future__ import annotations

import re
from collections import Counter
from enum import Enum


class Genre(str, Enum):
    TRANSCRIPT = "transcript"
    EMAIL = "email"
    SPEC = "spec"              # technical document / specification
    SUMMARY = "summary"
    NARRATIVE = "narrative"
    CHAT = "chat"
    REFERENCE = "reference"
    OTHER = "other"            # safe fallback → no guidance → today's generic extraction


# Genre → a short extraction-prompt hint. OTHER (and anything unknown) → "" (generic prompt).
_GUIDANCE: dict[str, str] = {
    Genre.TRANSCRIPT.value: (
        "This is a conversation transcript. Treat speakers as people; capture decisions, action "
        "items, and commitments as claims attached to the relevant person or topic."),
    Genre.EMAIL.value: (
        "This is an email. Capture the sender and recipients as people, the subject/thread as "
        "context, and explicit asks or commitments as claims."),
    Genre.SPEC.value: (
        "This is a technical document or specification. Capture components, requirements, and "
        "constraints as entities and claims; prefer precise, atomic claims."),
    Genre.SUMMARY.value: (
        "This is a summary or digest. Treat its points as already-distilled claims; capture the "
        "entities and conclusions it states."),
    Genre.NARRATIVE.value: (
        "This is a narrative or article. Extract the key people, organizations, and concepts and "
        "their stated relationships."),
    Genre.CHAT.value: (
        "This is a chat or thread log. Attribute statements to their participants; capture "
        "decisions and asks as claims."),
    Genre.REFERENCE.value: (
        "This is reference material or notes. Extract the defined entities and their stated "
        "attributes as claims."),
}


def genre_guidance(genre: str) -> str:
    """The extraction-prompt hint for a genre value. Unknown / OTHER / "" → "" (generic prompt)."""
    return _GUIDANCE.get(genre, "")


# Conservative, high-confidence structural detectors only. Ambiguity → "" (no guess). This runs on
# the no-LLM DESCRIBE path (user-provided description) and pre-seeds the LLM path as a hint.
_EMAIL_HEADER_RE = re.compile(r"^(from|to|subject|cc|bcc|date):\s", re.IGNORECASE | re.MULTILINE)
# A speaker turn: a short "Name:" prefix at line start (allow a leading VTT timestamp/cue).
_SPEAKER_TURN_RE = re.compile(r"^[ \t]*([A-Z][\w .'-]{0,30}):\s+\S", re.MULTILINE)


def sniff_genre(markdown: str | None, filename: str | None) -> str:
    """A genre value from cheap structural signals, or "" when nothing is confident. Never raises."""
    try:
        text = markdown or ""
        name = (filename or "").lower()

        # Transcript: an explicit WebVTT header, or a .vtt file.
        # (.vtt is not yet an ingest-supported extension — anticipatory; the WEBVTT header check above covers pasted transcripts)
        if text.lstrip().startswith("WEBVTT") or name.endswith(".vtt"):
            return Genre.TRANSCRIPT.value

        # Email: a cluster of RFC822 headers near the top (need both an addressy header and Subject).
        head = "\n".join(text.splitlines()[:15])
        header_kinds = {m.group(1).lower() for m in _EMAIL_HEADER_RE.finditer(head)}
        if {"from", "to"} & header_kinds and "subject" in header_kinds:
            return Genre.EMAIL.value

        # Transcript: back-and-forth dialogue — ≥2 distinct speakers AND at least one speaker
        # recurs (≥2 turns). Recurrence is what separates a real transcript from "Label:" prose
        # (Note:/Warning:/Status:), where each label appears once and never alternates.
        speaker_counts = Counter(m.group(1).strip() for m in _SPEAKER_TURN_RE.finditer(text))
        recurring = sum(1 for c in speaker_counts.values() if c >= 2)
        if len(speaker_counts) >= 2 and recurring >= 1:
            return Genre.TRANSCRIPT.value

        return ""
    except Exception:  # noqa: BLE001 — a heuristic must never break ingestion
        return ""
