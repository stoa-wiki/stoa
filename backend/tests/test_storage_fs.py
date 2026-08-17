from stoa.providers.storage import FilesystemStorage


def test_put_then_get_roundtrip(tmp_path):
    store = FilesystemStorage(root=str(tmp_path))
    uri = store.put("brains/b1/raw/doc.txt", b"hello world")
    assert uri == "file://brains/b1/raw/doc.txt"
    assert store.get("brains/b1/raw/doc.txt") == b"hello world"


def test_exists(tmp_path):
    store = FilesystemStorage(root=str(tmp_path))
    assert store.exists("missing.txt") is False
    store.put("there.txt", b"x")
    assert store.exists("there.txt") is True


def test_get_missing_raises(tmp_path):
    store = FilesystemStorage(root=str(tmp_path))
    try:
        store.get("nope.txt")
        assert False, "expected KeyError"
    except KeyError:
        pass


def test_delete_removes_file_and_is_idempotent(tmp_path):
    store = FilesystemStorage(root=str(tmp_path))
    store.put("brains/b1/wiki/entities/alice.md", b"# Alice\n")
    assert store.exists("brains/b1/wiki/entities/alice.md") is True
    store.delete("brains/b1/wiki/entities/alice.md")
    assert store.exists("brains/b1/wiki/entities/alice.md") is False
    # idempotent: deleting an absent key does not raise
    store.delete("brains/b1/wiki/entities/alice.md")


def test_list_prefix_returns_bare_keys_recursively_and_is_boundary_correct(tmp_path):
    store = FilesystemStorage(root=str(tmp_path))
    store.put("brains/b1/raw/s/doc.bin", b"a")
    store.put("brains/b1/extraction/s.json", b"b")
    store.put("brains/b1/wiki/entities/alice.md", b"c")
    store.put("brains/b2/raw/s/doc.bin", b"d")   # a sibling brain — must NOT be listed
    got = set(store.list_prefix("brains/b1/"))
    assert got == {"brains/b1/raw/s/doc.bin", "brains/b1/extraction/s.json",
                   "brains/b1/wiki/entities/alice.md"}
    # returned keys feed straight back into delete()
    for k in got:
        store.delete(k)
    assert store.list_prefix("brains/b1/") == []
    assert store.exists("brains/b2/raw/s/doc.bin") is True   # sibling untouched


def test_list_prefix_missing_prefix_is_empty(tmp_path):
    store = FilesystemStorage(root=str(tmp_path))
    assert store.list_prefix("brains/nope/") == []
