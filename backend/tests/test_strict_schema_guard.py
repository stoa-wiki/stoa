"""HARD CI guard (red-team fix 3): both live structured-output schemas must stay
OpenAI-strict-mode compatible.

The schemas are hand-authored dicts (NOT Pydantic-generated), so there's no type-system guardrail —
a future edit that adds an optional field, drops `additionalProperties:false`, or nests too deep
would silently break strict `response_format` json_schema on OpenAI (a 400 in prod). This test
asserts OpenAI's strict-mode rules (the strictest — Bedrock auto-injects additionalProperties, so we
validate against OpenAI) so such an edit fails LOUDLY in CI instead.

OpenAI strict-mode rules asserted:
  * every object sets additionalProperties: false
  * every object lists ALL its properties in `required`
  * object nesting depth stays small (<= 5; we assert <= 3, today's shape)
  * enums are small (no oversized enum sets)
"""
from stoa.ingest.describe import _DESCRIBE_SCHEMA
from stoa.ingest.extract import _extraction_schema

_MAX_DEPTH = 3          # today: root -> array -> object
_MAX_ENUM = 100         # OpenAI's strict-mode enum ceiling is far higher; a small guard for our KB


def _walk(node: dict, depth: int, path: str) -> list[str]:
    """Return a list of strict-mode violation strings for `node` (recursively). Empty = compliant."""
    errors: list[str] = []
    t = node.get("type")
    if t == "object":
        if node.get("additionalProperties") is not False:
            errors.append(f"{path}: object must set additionalProperties: false")
        props = node.get("properties", {})
        required = set(node.get("required", []))
        missing = set(props) - required
        if missing:
            errors.append(f"{path}: every property must be required; missing {sorted(missing)}")
        if depth + 1 > _MAX_DEPTH:
            errors.append(f"{path}: object nesting exceeds depth {_MAX_DEPTH}")
        for name, sub in props.items():
            errors += _walk(sub, depth + 1, f"{path}.{name}")
    elif t == "array":
        items = node.get("items")
        if isinstance(items, dict):
            errors += _walk(items, depth + 1, f"{path}[]")
    if "enum" in node:
        vals = node["enum"]
        if not isinstance(vals, list) or len(vals) > _MAX_ENUM:
            errors.append(f"{path}: enum too large / malformed ({len(vals)} values)")
    return errors


def _assert_strict(schema: dict, name: str) -> None:
    # The root itself must be a strict object.
    errors = _walk(schema, 0, name)
    assert schema.get("type") == "object", f"{name}: root must be an object"
    assert not errors, f"{name} is NOT OpenAI-strict-compatible:\n" + "\n".join(errors)


def test_extraction_schema_is_openai_strict_compatible():
    # EVERY live variant must stay strict across the span (Feature A) × valid-time (Feature C) toggles.
    # Feature A adds a required `quote`; Feature C adds required valid_from/valid_to/valid_precision as
    # nullable-UNIONS ({"type":["string","null"]}) — still strict because every property is required
    # (O1: a naked optional would 400 on OpenAI/gpt-5.6; a nullable-union in `required` is the fix).
    for span in (False, True):
        for vt in (False, True):
            _assert_strict(_extraction_schema(extraction_span=span, extraction_valid_time=vt),
                           f"_EXTRACTION_SCHEMA(span={span}, valid_time={vt})")


def test_describe_schema_is_openai_strict_compatible():
    _assert_strict(_DESCRIBE_SCHEMA, "_DESCRIBE_SCHEMA")


def test_guard_catches_a_missing_required_field():
    # Sanity: the guard actually fails on a non-compliant schema (an optional field under strict).
    bad = {"type": "object", "additionalProperties": False,
           "properties": {"a": {"type": "string"}, "b": {"type": "string"}}, "required": ["a"]}
    assert _walk(bad, 0, "bad")   # non-empty → violation detected


def test_guard_catches_missing_additional_properties_false():
    bad = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
    assert any("additionalProperties" in e for e in _walk(bad, 0, "bad"))
