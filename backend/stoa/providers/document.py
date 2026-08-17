import io
from abc import ABC, abstractmethod
from pathlib import Path

from markitdown import MarkItDown

from stoa.config import Settings


class DocumentConverter(ABC):
    """Converts raw document bytes (PDF/Word/text/etc.) into LLM-friendly markdown."""

    @abstractmethod
    def to_markdown(self, data: bytes, filename: str) -> str:
        """Return a markdown rendering of the document. `filename` supplies the extension hint."""


class MarkItDownConverter(DocumentConverter):
    def __init__(self) -> None:
        self._md = MarkItDown()

    def to_markdown(self, data: bytes, filename: str) -> str:
        ext = Path(filename).suffix or ".txt"
        result = self._md.convert_stream(io.BytesIO(data), file_extension=ext)
        return result.text_content


def get_converter(settings: Settings) -> DocumentConverter:
    """Resolve the configured document converter. Delegates to the name-keyed provider REGISTRY
    so Docling/Textract can slot in behind the same DocumentConverter interface WITHOUT
    editing the engine; only "markitdown" ships today (the byte-identical default). An unregistered
    document_converter raises a loud, actionable ValueError naming it."""
    from stoa.providers.registry import build_converter
    return build_converter(settings)
