from stoa.ingest.filetypes import supported_file_error


def test_supported_types_return_none():
    for name in ["a.pdf", "b.docx", "c.pptx", "d.xlsx", "e.xls", "f.txt", "g.md",
                 "h.html", "i.csv", "j.json", "UPPER.PDF"]:
        assert supported_file_error(name) is None, name


def test_unsupported_type_returns_named_message():
    msg = supported_file_error("deck.key")
    assert msg is not None
    assert ".key" in msg
    assert "PDF" in msg and "Word" in msg and "PowerPoint" in msg


def test_no_extension_is_treated_as_text():
    assert supported_file_error("README") is None
