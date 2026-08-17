import io

from stoa.providers.document import MarkItDownConverter, get_converter
from stoa.config import Settings


def test_converts_text_bytes_to_markdown():
    conv = MarkItDownConverter()
    md = conv.to_markdown(b"# Title\n\nAlice joined Acme in 2020.", filename="notes.txt")
    assert "Alice joined Acme" in md
    assert "Title" in md


def test_factory_returns_markitdown_by_default():
    assert isinstance(get_converter(Settings(_env_file=None)), MarkItDownConverter)
