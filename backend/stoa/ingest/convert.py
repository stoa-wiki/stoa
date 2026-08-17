from stoa.providers.document import DocumentConverter


def convert_document(converter: DocumentConverter, data: bytes, filename: str) -> str:
    """Stage 2: raw bytes -> LLM-friendly markdown."""
    return converter.to_markdown(data, filename)
