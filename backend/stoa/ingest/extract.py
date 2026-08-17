from pydantic import ValidationError

from stoa.ingest.genre import genre_guidance
from stoa.ingest.schemas import ChunkText, ExtractionResult
from stoa.providers.llm import LLMProvider


class ExtractionError(ValueError):
    """Raised when the LLM's extraction output cannot be parsed into an ExtractionResult."""

# The prompt still asks for JSON in prose: tool-calling (LiteLLMProvider) enforces shape, but the
# base-class complete_structured fallback uses plain text completion, so the prose still guides it.
_EXTRACTION_PROMPT = """You extract a knowledge graph from a document for a knowledge base.
This knowledge base is about: {brain_description}
The user describes this source as: {context_note}
{guidance_block}{known_entities_block}{type_shortlist_block}
From the text below, extract:
- entities: notable people, organizations, concepts, places (name, type, short summary)
- relationships: typed links between two entities (source, target, relation)
- claims: atomic factual statements, each attached to one entity{claim_quote_bullet}{claim_valid_time_bullet}

Return ONLY valid JSON of the form:
{{"entities":[{{"name":"","type":"","summary":""}}],
 "relationships":[{{"source":"","target":"","relation":""}}],
 "claims":[{{"entity":"","text":""{claim_quote_field}{claim_valid_time_field}}}]}}

--- TEXT ---
{text}
--- END TEXT ---"""

# When extraction_span is on, ask the model to also copy the EXACT verbatim
# substring from the text that supports each claim (the faithfulness gate then locates it — a claim
# whose quote can't be found is flagged as a likely hallucination). The two fragments are empty when
# the toggle is off, so build_extraction_prompt is BYTE-IDENTICAL to the base prompt in that case.
_CLAIM_QUOTE_BULLET = ("\n- quote: for EACH claim, the exact verbatim substring copied WORD-FOR-WORD "
                       "from the text above that states it (do not paraphrase; copy it exactly)")
_CLAIM_QUOTE_FIELD = ',"quote":""'

# Bitemporal-lite: when extraction_valid_time is on, ask the model for the real-world
# validity of each claim — but ONLY when the source EXPLICITLY states a date. This is the fabrication
# guard's first line: a mis-extracted date is worse than none, so the instruction is emphatic about
# emitting null for anything relative/vague and NEVER inferring. Empty when the toggle is off, so
# build_extraction_prompt stays BYTE-IDENTICAL to the base prompt then.
_CLAIM_VALID_TIME_BULLET = (
    "\n- valid_from / valid_to: for EACH claim, the real-world dates the claim is valid, as ISO-8601 "
    "strings (YYYY, YYYY-MM, YYYY-MM-DD, or a full datetime) — valid_from when the source states a start "
    "(\"since\", \"from\", \"as of\", \"starting\"), valid_to when it states an end (\"until\", \"through\", "
    "\"to\"). valid_precision is one of year|month|day|datetime matching the granularity stated. "
    "CRITICAL: emit null for ANY field the source does NOT state as an EXPLICIT date. Relative or vague "
    "time (\"recently\", \"last year\", \"in Q1\", \"a while ago\") MUST be null. NEVER infer, guess, or "
    "compute a date — if it is not written explicitly in the text, it is null.")
_CLAIM_VALID_TIME_FIELD = ',"valid_from":null,"valid_to":null,"valid_precision":null'


def _known_entities_block(known_entities: list[str] | None) -> str:
    if not known_entities:
        return ""
    names = ", ".join(known_entities)
    return ("This knowledge base already knows these entities — reuse these exact names "
            f"if the text refers to them: {names}\n")


_MAX_TYPE_LABEL_CHARS = 64


def _sanitize_type_label(label: str) -> str:
    """Prompt-injection channel (B/F1): a `canonical_label` is attacker-AUTHORABLE — it can be
    planted locally or ride in on an imported bundle, and it lands in EVERY future EXTRACT prompt via the
    soft-prior block below. Strip control chars + newlines and collapse whitespace (so a label can't add
    its own instruction lines to the prompt), then cap length so an over-long label can't smuggle a
    payload. `str.isprintable()` drops control/line-separator chars while keeping ordinary (incl.
    non-ASCII / cross-lingual) letters, so legitimate labels survive."""
    cleaned = "".join(ch for ch in (label or "") if ch.isprintable())
    cleaned = " ".join(cleaned.split())
    return cleaned[:_MAX_TYPE_LABEL_CHARS]


def _type_shortlist_block(type_shortlist: list[str] | None) -> str:
    """A SOFT prior over each entity's `type`: list the entity types this brain already uses
    and instruct REUSE when one fits — while leaving `type` a FREE string so a genuinely new type is
    still captured (the escape hatch; NOT a hard enum, which would force-fit + degrade extraction).
    Empty when the brain has no vocabulary, so the prompt is byte-identical to the no-prior prompt.
    Each label is SANITIZED so a crafted/imported label can't inject instructions."""
    if not type_shortlist:
        return ""
    clean_labels = [s for s in (_sanitize_type_label(lbl) for lbl in type_shortlist) if s]
    if not clean_labels:
        return ""
    labels = ", ".join(clean_labels)
    return ("For each entity's `type`, REUSE one of the entity types this knowledge base already uses "
            "when one fits the entity; only invent a new type label when none of these fits: "
            f"{labels}\n")


def _guidance_block(source_description: str, genre: str) -> str:
    """An optional content-aware guidance block. Empty when there's nothing to say, so the
    prompt is byte-identical to the no-guidance prompt for the no-genre path."""
    parts: list[str] = []
    hint = genre_guidance(genre)
    if hint:
        parts.append(hint)
    if source_description.strip():
        parts.append(f"This specific document is described as: {source_description.strip()}")
    return ("\n".join(parts) + "\n") if parts else ""


def build_extraction_prompt(chunks: list[ChunkText], context_note: str, *,
                            brain_description: str = "",
                            known_entities: list[str] | None = None,
                            source_description: str = "", genre: str = "",
                            type_shortlist: list[str] | None = None,
                            extraction_span: bool = True,
                            extraction_valid_time: bool = True) -> str:
    text = "\n\n".join(c.text for c in chunks)
    return _EXTRACTION_PROMPT.format(
        brain_description=brain_description or "(no description)",
        context_note=context_note or "(no description)",
        guidance_block=_guidance_block(source_description, genre),
        known_entities_block=_known_entities_block(known_entities),
        type_shortlist_block=_type_shortlist_block(type_shortlist),
        claim_quote_bullet=(_CLAIM_QUOTE_BULLET if extraction_span else ""),
        claim_quote_field=(_CLAIM_QUOTE_FIELD if extraction_span else ""),
        claim_valid_time_bullet=(_CLAIM_VALID_TIME_BULLET if extraction_valid_time else ""),
        claim_valid_time_field=(_CLAIM_VALID_TIME_FIELD if extraction_valid_time else ""),
        text=text,
    )


def _extraction_schema(extraction_span: bool = True, extraction_valid_time: bool = True) -> dict:
    """The forced-structured-output schema. When extraction_span is on the claim object also carries a
    required `quote`; when extraction_valid_time is on it carries required valid_from /
    valid_to / valid_precision. Both off → byte-identical to the base schema (the eval
    off-arm). Built fresh per call so the shapes never alias one shared mutable dict.

    Strict-safety: the valid-time fields are nullable-UNION types ({"type": ["string","null"]}) kept
    in `required` — NOT naked optionals. OpenAI strict-mode requires EVERY property in `required`, so an
    'optional' field must be expressed as a union with null (a bare optional 400s on OpenAI/gpt-5.6).
    test_strict_schema_guard.py is the CI backstop."""
    claim_props: dict = {"entity": {"type": "string"}, "text": {"type": "string"}}
    claim_required = ["entity", "text"]
    if extraction_span:
        claim_props["quote"] = {"type": "string"}
        claim_required = claim_required + ["quote"]
    if extraction_valid_time:
        for f in ("valid_from", "valid_to", "valid_precision"):
            claim_props[f] = {"type": ["string", "null"]}
            claim_required = claim_required + [f]
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "entities": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
                "name": {"type": "string"}, "type": {"type": "string"}, "summary": {"type": "string"}},
                "required": ["name", "type", "summary"]}},
            "relationships": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
                "source": {"type": "string"}, "target": {"type": "string"}, "relation": {"type": "string"}},
                "required": ["source", "target", "relation"]}},
            "claims": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                "properties": claim_props, "required": claim_required}},
        },
        "required": ["entities", "relationships", "claims"],
    }


def extract(llm: LLMProvider, chunks: list[ChunkText], context_note: str, *,
            brain_description: str = "", known_entities: list[str] | None = None,
            source_description: str = "", genre: str = "",
            type_shortlist: list[str] | None = None,
            extraction_span: bool = True,
            extraction_valid_time: bool = True,
            repair_attempts: int | None = None) -> ExtractionResult:
    """Stage 5: the LLM produces structured entities/relationships/claims via tool-calling, so the
    model returns schema-shaped JSON rather than free text that might not parse. On a parse/validation
    slip (rare with tool-calling, but real LLMs occasionally still slip), repair-retry up to
    `repair_attempts` times (default from Settings), feeding the error back, then ExtractionError."""
    if repair_attempts is None:
        from stoa.config import Settings
        repair_attempts = Settings().extract_repair_attempts
    prompt = build_extraction_prompt(chunks, context_note, brain_description=brain_description,
                                     known_entities=known_entities,
                                     source_description=source_description, genre=genre,
                                     type_shortlist=type_shortlist,
                                     extraction_span=extraction_span,
                                     extraction_valid_time=extraction_valid_time)
    schema = _extraction_schema(extraction_span, extraction_valid_time)
    last_err: str | None = None
    for attempt in range(repair_attempts + 1):
        ask = prompt if attempt == 0 else (
            f"{prompt}\n\nYour previous response could not be parsed ({last_err}). "
            "Return ONLY a valid result via the emit_knowledge_graph tool.")
        try:
            data = llm.complete_structured(ask, schema=schema,
                                           tool_name="emit_knowledge_graph")
            return ExtractionResult.model_validate(data)
        except (ValueError, ValidationError) as e:
            last_err = str(e)
    raise ExtractionError(
        f"could not parse extraction output after {repair_attempts + 1} attempt(s): {last_err}")
