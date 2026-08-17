from stoa.ingest.convert import convert_document
from stoa.providers.document import MarkItDownConverter


def test_convert_document_returns_markdown():
    md = convert_document(MarkItDownConverter(), b"# H\n\nbody text here", "a.txt")
    assert "body text here" in md
