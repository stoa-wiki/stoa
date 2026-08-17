import tomllib
from pathlib import Path


def test_flashrank_is_optional_not_core():
    data = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())
    core = " ".join(data["project"]["dependencies"])
    assert "flashrank" not in core           # NOT a core dependency
    extras = data["project"].get("optional-dependencies", {})
    assert any("flashrank" in dep for dep in extras.get("reranker-local", []))


def test_core_imports_without_flashrank():
    # Importing the reranker module must not require flashrank (lazy import).
    import stoa.providers.reranker  # noqa: F401
