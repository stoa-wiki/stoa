from pathlib import Path

# Extensions stoa can convert today (MarkItDown + the docx/pdf/pptx/xlsx extras, plus the
# plaintext/markup types MarkItDown reads natively). Extensionless files are read as text.
SUPPORTED_EXTENSIONS = {
    ".pdf", ".docx", ".pptx", ".xlsx", ".xls",
    ".txt", ".md", ".markdown", ".html", ".htm", ".csv", ".json", ".rtf", ".epub",
}

_SUPPORTED_HUMAN = "PDF, Word, PowerPoint, Excel, text, Markdown, HTML, CSV"


def supported_file_error(filename: str) -> str | None:
    """Return a clear, named message if this file's type isn't supported yet, else None.
    Extensionless files are treated as plain text (supported)."""
    ext = Path(filename).suffix.lower()
    if not ext or ext in SUPPORTED_EXTENSIONS:
        return None
    return (f"{ext} files aren't supported yet. "
            f"Supported types: {_SUPPORTED_HUMAN}.")
