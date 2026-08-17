"""LocalEmbedder: a bundled, free, offline, no-torch ONNX embedder via fastembed, the
symmetric twin of the FlashRank LocalReranker. fastembed is an OPTIONAL extra and imported lazily,
so core stoa never needs it; a missing dep raises a friendly ProviderConfigError. Mirrors the
reranker test's fake-module injection so these run with fastembed absent."""
import sys
import tomllib
import types
from pathlib import Path

import pytest

from stoa.providers.errors import ProviderConfigError


def _install_fake_fastembed(monkeypatch, *, dim=384, capture=None):
    """Install a fake `fastembed` module. TextEmbedding(model_name=...).embed(list[str]) yields a
    numpy-like vector per input. `capture` records the model_name the class was built with, so a
    test can assert the id→name mapping (no path injection)."""
    mod = types.ModuleType("fastembed")

    class TextEmbedding:
        def __init__(self, model_name=None, **kw):
            self.model_name = model_name
            if capture is not None:
                capture["model_name"] = model_name

        def embed(self, texts):
            for _t in texts:
                yield [0.1] * dim   # deterministic fixed-dim vector

    mod.TextEmbedding = TextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", mod)
    return mod


# --- the optional-dep contract (mirrors test_reranker_optional_dep) --------------------------------

def test_fastembed_is_optional_not_core():
    data = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())
    core = " ".join(data["project"]["dependencies"])
    assert "fastembed" not in core          # NOT a core dependency
    extras = data["project"].get("optional-dependencies", {})
    assert any("fastembed" in dep for dep in extras.get("embedder-local", []))


def test_core_imports_without_fastembed():
    import stoa.providers.local_embedder  # noqa: F401 — lazy import, must not require fastembed


# --- local/ dispatch + dimension --------------------------------------------------------------------

def test_local_embedder_returns_a_float_vector(monkeypatch):
    from stoa.providers.local_embedder import LocalEmbedder
    _install_fake_fastembed(monkeypatch, dim=384)
    vec = LocalEmbedder("local/bge-small-en-v1.5").embed("hello world")
    assert isinstance(vec, list) and len(vec) == 384
    assert all(isinstance(x, float) for x in vec)


def test_local_embedder_model_id_reported(monkeypatch):
    from stoa.providers.local_embedder import LocalEmbedder
    _install_fake_fastembed(monkeypatch)
    assert LocalEmbedder("local/bge-small-en-v1.5").model_id == "local/bge-small-en-v1.5"


def test_bare_local_id_falls_back_to_default_model(monkeypatch):
    from stoa.providers.local_embedder import LocalEmbedder, _DEFAULT_LOCAL_EMBED_MODEL
    cap: dict = {}
    _install_fake_fastembed(monkeypatch, capture=cap)
    LocalEmbedder("local/").embed("x")   # empty name after the prefix → default
    assert _DEFAULT_LOCAL_EMBED_MODEL in cap["model_name"]


# --- missing dep → friendly, actionable error (mirrors LocalReranker) -------------------------------

def test_missing_fastembed_raises_actionable_config_error(monkeypatch):
    from stoa.providers.local_embedder import LocalEmbedder
    monkeypatch.setitem(sys.modules, "fastembed", None)   # import fastembed -> ImportError
    with pytest.raises(ProviderConfigError) as exc:
        LocalEmbedder("local/bge-small-en-v1.5").embed("x")
    msg = str(exc.value).lower()
    assert "fastembed" in msg
    assert "embedder-local" in msg   # names the exact extra to install


# --- red-team-lite: the HF fetch path takes NO arbitrary path / URL ---------------------------------

def test_model_name_maps_to_curated_hf_id_no_injection(monkeypatch):
    """The name handed to fastembed is derived PURELY from the `local/<name>` id via a curated alias
    map — never an arbitrary filesystem path or URL. bge-small-en-v1.5 → BAAI/bge-small-en-v1.5."""
    from stoa.providers.local_embedder import LocalEmbedder
    cap: dict = {}
    _install_fake_fastembed(monkeypatch, capture=cap)
    LocalEmbedder("local/bge-small-en-v1.5").embed("x")
    assert cap["model_name"] == "BAAI/bge-small-en-v1.5"


def test_path_traversal_id_is_not_passed_as_a_filesystem_path(monkeypatch):
    """A hostile id like `local/../../etc/passwd` must NOT reach fastembed verbatim as a path — the
    resolver only forwards a bare model name (no '/', no '..'), so a traversal string is neutralized
    to its last path segment and fastembed (not stoa) validates it against its supported-models set."""
    from stoa.providers.local_embedder import LocalEmbedder
    cap: dict = {}
    _install_fake_fastembed(monkeypatch, capture=cap)
    LocalEmbedder("local/../../etc/passwd").embed("x")
    assert ".." not in cap["model_name"]
    assert "/etc/" not in cap["model_name"]
    assert not cap["model_name"].startswith("/")


def test_offline_load_failure_maps_to_config_error_not_crash(monkeypatch):
    """A first-run HF fetch that fails offline (HF_HUB_OFFLINE with no cache) must surface a friendly
    ProviderConfigError, never a raw fastembed/network traceback into ingest."""
    from stoa.providers.local_embedder import LocalEmbedder
    mod = types.ModuleType("fastembed")

    class TextEmbedding:
        def __init__(self, model_name=None, **kw):
            raise RuntimeError("Could not reach huggingface.co (HF_HUB_OFFLINE=1, model not cached)")

    mod.TextEmbedding = TextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", mod)
    with pytest.raises(ProviderConfigError) as exc:
        LocalEmbedder("local/bge-small-en-v1.5").embed("x")
    assert "bge-small-en-v1.5" in str(exc.value)


def test_get_local_embedder_caches_per_model(monkeypatch):
    """The module-level factory caches one loaded embedder per model id so the ONNX model isn't
    reloaded for every row of a brain-scoped ingest (embed() is called per chunk/claim)."""
    from stoa.providers import local_embedder as le
    _install_fake_fastembed(monkeypatch)
    le._LOCAL_EMBEDDER_CACHE.clear()
    a = le.get_local_embedder("local/bge-small-en-v1.5")
    b = le.get_local_embedder("local/bge-small-en-v1.5")
    assert a is b   # same instance reused
