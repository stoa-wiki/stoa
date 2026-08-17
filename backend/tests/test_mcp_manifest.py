"""The MCP surface manifest (anti-drift): a machine-readable snapshot of stoa's tool surface + error
catalog that the connect-doc generator consumes, so the skill's tool-facts are DERIVED not copied.
build_surface_manifest introspects the real built server (fake providers), so it always reflects
the actual code."""
from __future__ import annotations

from stoa.mcp.manifest import ERROR_CATALOG, LEAN5_NAMES, build_surface_manifest


def test_manifest_lists_the_lean5_tools_with_descriptions():
    m = build_surface_manifest()
    names = {t["name"] for t in m["tools"]}
    assert names == set(LEAN5_NAMES)
    ask = next(t for t in m["tools"] if t["name"] == "stoa_ask")
    # The description is the CONTRACT the client model reads — must be carried verbatim.
    assert "cited" in ask["description"].lower()
    assert ask["read_only"] is True
    # Params come from the tool's JSON schema (question required; brain/detail optional).
    assert "question" in ask["params"]
    assert ask["params"]["question"]["required"] is True


def test_ingest_tool_marked_write():
    m = build_surface_manifest()
    ing = next(t for t in m["tools"] if t["name"] == "stoa_ingest_document")
    assert ing["read_only"] is False


def test_error_catalog_has_next_steps():
    # Each catalog entry pairs the user-facing error with the agent's next step.
    assert any("read-only" in e["error"].lower() for e in ERROR_CATALOG)
    for e in ERROR_CATALOG:
        assert e["error"] and e["next_step"]


def test_manifest_is_json_serializable_and_stable_shape():
    import json
    m = build_surface_manifest()
    json.dumps(m)  # must not raise
    assert set(m.keys()) == {"tools", "errors"}


# --- ERROR_CATALOG anti-drift pin -------------------------------------------------------------
# The catalog is HAND-CURATED (the source error strings are scattered + paired with human next-
# steps, so they can't be code-introspected like the tool facts). The mirror test only checks
# the committed snapshot against build_surface_manifest() output — both stay in agreement even if
# someone edits "This token is read-only." in deps.py and forgets the catalog. This test closes
# that gap: it asserts each catalog error's stable, NON-INTERPOLATED fragment still literally
# appears in its source module, so editing the source string without touching the catalog goes RED.
#
# Each pair is (substring_that_must_appear, source_file_relative_to_backend/). Interpolated entries
# (the `…`-placeholder ones) can't match exactly, so we pin a stable non-interpolated slice. Adding
# a future catalog entry + its source pin is ONE line here. The upload_required entry is a synthetic
# description, not a source string, so it's pinned to a real fragment of ingest_io.py's message.
_CATALOG_SOURCE_PINS = [
    ("This token is read-only.", "stoa/auth/deps.py"),
    ("You have read-only access to this brain.", "stoa/auth/deps.py"),
    ("Pass `brain`", "stoa/mcp/brains.py"),                          # multiple-brains
    ("Call stoa_list_brains to see yours.", "stoa/mcp/brains.py"),   # brain-not-found
    ("Try stoa_ask, or check the exact name.", "stoa/mcp/tools.py"),  # entity-not-found
    ("read or convert the file yourself", "stoa/mcp/ingest_io.py"),   # upload_required message
]


def test_catalog_strings_are_pinned_to_their_source():
    """Every ERROR_CATALOG fragment must still exist verbatim in its source module — the guard back
    to the code that the snapshot mirror can't provide. Goes red if a source string is edited
    without updating the catalog (or vice versa)."""
    import pathlib
    backend = pathlib.Path(__file__).resolve().parent.parent  # backend/
    for substring, source_rel in _CATALOG_SOURCE_PINS:
        text = (backend / source_rel).read_text(encoding="utf-8")
        assert substring in text, (
            f"catalog fragment {substring!r} no longer found in {source_rel} — the source string "
            f"changed but ERROR_CATALOG (or this pin) wasn't updated.")


def test_every_catalog_entry_has_a_source_pin():
    """A catalog entry with no pin is a silent hole (it'd never be checked against the source). Hold
    a strict 1:1 invariant — one source pin per catalog entry — so ADDING a catalog entry without
    also adding its pin goes RED here. (A shared-fragment cross-match is too fragile: the catalog
    paraphrases some source strings, e.g. 'read/convert' vs the source's 'read or convert'.)"""
    assert len(_CATALOG_SOURCE_PINS) == len(ERROR_CATALOG), (
        "each ERROR_CATALOG entry needs exactly one source pin in _CATALOG_SOURCE_PINS — an "
        "unpinned entry can drift from its source undetected.")
