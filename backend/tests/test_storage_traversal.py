"""Path-traversal / absolute / NUL-byte hardening for FilesystemStorage (red-team F2).

FilesystemStorage joins `self.root / key` with no sanitization. Two exploit primitives were
proven live via the MCP `stoa_ingest_document` tool:

  * WRITE — an agent-controlled `title` flows into `_raw_key` → `storage.put(root / key)`, so
    `title="../../../../tmp/PWNED"` escapes the storage root and writes an arbitrary file.
  * READ — `file_uri` flows into `storage.get(file_uri)`, so a traversal/absolute key reads an
    arbitrary server-local file (e.g. `/etc/passwd`) into a brain.

The guard lives in FilesystemStorage so BOTH primitives (and the pre-existing UI upload path,
which feeds `file.filename` into `_raw_key` identically) are covered by one fix. These tests
assert the guard REJECTS traversal/absolute/NUL keys and never touches disk outside the root,
while ALLOWING every legitimate root-relative key shape.
"""

from __future__ import annotations

import pytest

from stoa.providers.storage import FilesystemStorage


# ---------------------------------------------------------------------------
# Rejection: keys that escape the root must raise AND must not touch disk.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_key",
    [
        "../escape.md",                       # single parent traversal (WRITE primitive)
        "../../etc/hosts",                    # multi-level traversal (READ primitive)
        "../../../../tmp/PWNED",              # the proven live exploit title
        "brains/b1/../../../../tmp/PWNED",    # traversal buried mid-key
        "a/b/../../../c",                     # traversal that nets out above root
    ],
)
def test_put_rejects_traversal(tmp_path, bad_key):
    store = FilesystemStorage(root=str(tmp_path))
    with pytest.raises((ValueError, KeyError)):
        store.put(bad_key, b"pwned")
    # The escape target must not have been created anywhere on disk.
    assert not (tmp_path.parent / "escape.md").exists()
    assert not (tmp_path.parent / "PWNED").exists()


@pytest.mark.parametrize(
    "bad_key",
    [
        "../../etc/hosts",
        "../escape.md",
        "brains/b1/../../../../etc/passwd",
    ],
)
def test_get_rejects_traversal(tmp_path, bad_key):
    store = FilesystemStorage(root=str(tmp_path))
    with pytest.raises((ValueError, KeyError)):
        store.get(bad_key)


def test_read_primitive_cannot_reach_real_outside_file(tmp_path):
    """The concrete READ exploit: a sibling file outside root must be unreadable via traversal."""
    secret = tmp_path.parent / "secret_outside_root.txt"
    secret.write_bytes(b"TOP SECRET")
    try:
        store = FilesystemStorage(root=str(tmp_path))
        with pytest.raises((ValueError, KeyError)):
            store.get(f"../{secret.name}")
    finally:
        secret.unlink(missing_ok=True)


def test_absolute_key_rejected(tmp_path):
    store = FilesystemStorage(root=str(tmp_path))
    # Absolute key would otherwise be honored verbatim by `root / "/etc/passwd"` == "/etc/passwd".
    with pytest.raises((ValueError, KeyError)):
        store.get("/etc/passwd")
    with pytest.raises((ValueError, KeyError)):
        store.put("/tmp/PWNED_ABS", b"x")
    assert not __import__("pathlib").Path("/tmp/PWNED_ABS").exists()


def test_nul_byte_key_rejected(tmp_path):
    store = FilesystemStorage(root=str(tmp_path))
    with pytest.raises((ValueError, KeyError)):
        store.put("evil\x00.md", b"x")
    with pytest.raises((ValueError, KeyError)):
        store.get("evil\x00.md")


@pytest.mark.parametrize(
    "bad_key",
    ["../escape.md", "/etc/passwd", "a/../../b"],
)
def test_exists_and_delete_reject_traversal(tmp_path, bad_key):
    store = FilesystemStorage(root=str(tmp_path))
    with pytest.raises((ValueError, KeyError)):
        store.exists(bad_key)
    with pytest.raises((ValueError, KeyError)):
        store.delete(bad_key)


# ---------------------------------------------------------------------------
# Allow-list: every legitimate root-relative key shape must still round-trip.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "good_key",
    [
        "brains/x/raw/y/doc.md",                      # raw source
        "brains/11111111-1111-1111-1111-111111111111/markdown/22222222-2222-2222-2222-222222222222/report.pdf.convert.md",
        "brains/b1/description/s1.txt",
        "brains/b1/genre/s1.txt",
        "owners/o1/settings.json",                    # owner-scoped key
        "graph/nodes.jsonl",                          # bundle keys
        "wiki/entities/alice.md",
        "brain.json",                                 # top-level bundle manifest
        "brains/b1/raw/s1/file.with.many.dots.md",
        "a/b/c/d/e/f/deeply/nested.txt",
    ],
)
def test_legitimate_keys_roundtrip(tmp_path, good_key):
    store = FilesystemStorage(root=str(tmp_path))
    uri = store.put(good_key, b"payload")
    assert uri == f"file://{good_key}"
    assert store.get(good_key) == b"payload"
    assert store.exists(good_key) is True
    store.delete(good_key)
    assert store.exists(good_key) is False


def test_legitimate_relative_dot_prefix_allowed(tmp_path):
    """A leading "./" is a no-op normalization that stays in root — must be allowed."""
    store = FilesystemStorage(root=str(tmp_path))
    store.put("./brains/b1/ok.md", b"z")
    assert store.get("./brains/b1/ok.md") == b"z"
