#!/usr/bin/env python3
"""Provider validation harness — prove every LLM provider stoa CLAIMS actually works.

For each provider the current environment can reach, this does two things:

  1. CONSTRUCT CHECK (always, zero network): assert `get_llm(settings)` builds cleanly for the
     provider's config. This catches the boot-crash class of misconfig — stoa's startup lifespan
     eagerly builds the LLM AND validates the embedder, so a bad provider config fails at BOOT, not
     on the first request. The cheap check is "does the provider construct without raising?".
  2. LIVE PROBE (when credentials are present): a tiny real call via the existing
     stoa.providers.validate.validate_provider — a `complete("ping")` (chat) and an `embed("ping")`
     (embedding) for the paid providers, or a `GET /api/tags` reachability probe for Ollama. This is
     the only place the harness touches the network, and only for a provider whose creds exist.

Providers are keyed by what the environment makes available:

  fake       always (test provider; construct + stub call, no network).
  ollama     if STOA_OLLAMA_BASE_URL is set OR localhost:11434 is reachable.
  bedrock    if an AWS credential chain resolves (the `default` profile is used when AWS_PROFILE is
             unset) OR STOA_BEDROCK_API_KEY is set. Region defaults to us-west-2 (the default model's
             cross-region inference profile).
  openai     if STOA_OPENAI_API_KEY is set.
  anthropic  if STOA_ANTHROPIC_API_KEY is set (also needs an embedder — STOA_AWS_REGION for Bedrock
             Titan, or STOA_MODEL_EMBED — or the construct check fails, which is a real FAIL).
  google     if STOA_GOOGLE_API_KEY is set (Gemini; Google HAS an embeddings API, so no embedder
             fallback is needed — the default gemini-embedding-001 is a real model).

Output: a PASS / SKIP / FAIL line per provider.
  PASS  = constructed AND (if creds present) the live call(s) succeeded.
  SKIP  = no credentials in this environment; prints the exact command to validate it.
  FAIL  = the provider IS configured but does not work (a release blocker).
Exit code is non-zero ONLY when there is a real FAIL — a SKIP never fails the run.

Optional end-to-end (gated): set RUN_PROVIDER_E2E=1 to additionally do a tiny real
`ingest` + `ask` of a fixture doc for each CONFIGURED provider and assert a non-empty, cited answer.
This needs a reachable Postgres (STOA_DATABASE_URL) with migrations applied.

USAGE (runs the backend `uv` environment automatically; re-execs itself under `uv run` from the
backend dir when stoa isn't importable, so it works from anywhere):

    python oss/scripts/validate_providers.py
    # or explicitly:  cd oss/backend && uv run python ../scripts/validate_providers.py

    # validate a key-gated provider by supplying its credential:
    STOA_OPENAI_API_KEY=sk-...            python oss/scripts/validate_providers.py
    STOA_ANTHROPIC_API_KEY=sk-ant-... STOA_AWS_REGION=us-west-2  python oss/scripts/validate_providers.py

    # add the real ingest+ask end-to-end (needs a database):
    RUN_PROVIDER_E2E=1                    python oss/scripts/validate_providers.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# --- Bootstrap: make sure we run inside the backend `uv` environment ---------------------------
# The harness imports stoa.* (which pulls litellm/boto3/pydantic), only installed in the backend
# venv. If stoa isn't importable, re-exec ourselves via `uv run python` from oss/backend so a bare
# `python oss/scripts/validate_providers.py` from the repo root just works. A sentinel env var
# guards against an infinite re-exec loop.
def _ensure_backend_env() -> None:
    try:
        import stoa  # noqa: F401
        return
    except Exception:  # noqa: BLE001 — any import failure means "not in the backend env"
        pass
    if os.environ.get("_STOA_VP_REEXEC") == "1":
        print("error: could not import `stoa` even under `uv run`. Run from the backend env:\n"
              "  cd oss/backend && uv run python ../scripts/validate_providers.py", file=sys.stderr)
        raise SystemExit(2)
    backend = Path(__file__).resolve().parent.parent / "backend"
    if not (backend / "pyproject.toml").exists():
        print(f"error: backend dir not found at {backend}; run from the repo.", file=sys.stderr)
        raise SystemExit(2)
    env = {**os.environ, "_STOA_VP_REEXEC": "1"}
    import subprocess
    print(f"(bootstrapping: re-exec under `uv run` from {backend})", file=sys.stderr)
    rc = subprocess.call(["uv", "run", "python", str(Path(__file__).resolve())],
                         cwd=str(backend), env=env)
    raise SystemExit(rc)


_ensure_backend_env()

# Imports below are safe now (we're in the backend env).
import socket  # noqa: E402
from stoa.config import Settings  # noqa: E402
from stoa.providers.egress_lock import allowed_prefixes  # noqa: E402
from stoa.providers.llm import get_llm  # noqa: E402
from stoa.providers.models import Task, resolve_model_config  # noqa: E402
from stoa.providers.validate import validate_provider  # noqa: E402

# ANSI helpers (fall back to plain text when not a tty).
_TTY = sys.stdout.isatty()
def _c(code: str, s: str) -> str:
    return f"\033[{code}m{s}\033[0m" if _TTY else s
GREEN = lambda s: _c("32", s)
RED = lambda s: _c("31", s)
YELLOW = lambda s: _c("33", s)
BOLD = lambda s: _c("1", s)

DEFAULT_BEDROCK_REGION = "us-west-2"


class Result:
    """One provider's outcome. status in {'PASS','SKIP','FAIL'}."""
    def __init__(self, provider: str):
        self.provider = provider
        self.status = "SKIP"
        self.construct = ""        # construct-check detail
        self.chat = ""             # chat-probe detail
        self.embed = ""            # embed-probe detail
        self.e2e = ""              # optional end-to-end detail
        self.hint = ""             # for SKIP: the command to validate it
        self.notes: list[str] = []


def _bedrock_creds_present() -> bool:
    """True when a Bedrock credential is reachable: a bearer token, or an AWS credential chain
    (the `default` profile when AWS_PROFILE is unset). No network — boto3 just resolves the chain."""
    if os.environ.get("STOA_BEDROCK_API_KEY"):
        return True
    try:
        import boto3
        profile = os.environ.get("AWS_PROFILE") or "default"
        try:
            sess = boto3.Session(profile_name=profile)
        except Exception:  # noqa: BLE001 — named profile missing; try the ambient chain
            sess = boto3.Session()
        return sess.get_credentials() is not None
    except Exception:  # noqa: BLE001 — no boto3 / no creds
        return False


def _ollama_reachable() -> tuple[bool, str]:
    """True when an Ollama endpoint is configured or the localhost default port is open."""
    if os.environ.get("STOA_OLLAMA_BASE_URL"):
        return True, os.environ["STOA_OLLAMA_BASE_URL"]
    # cheap TCP connect to the default local port — don't import httpx just to detect presence.
    try:
        with socket.create_connection(("localhost", 11434), timeout=0.5):
            return True, "http://localhost:11434"
    except OSError:
        return False, "http://localhost:11434"


def _settings_for(provider: str) -> Settings:
    """Build a Settings for `provider` from the current env plus the harness's opinionated defaults
    (Bedrock region us-west-2 when unset). Mirrors what an operator's .env would produce."""
    kwargs: dict = {"llm_provider": provider}
    if provider == "bedrock":
        kwargs["aws_region"] = os.environ.get("STOA_AWS_REGION") or DEFAULT_BEDROCK_REGION
        if os.environ.get("STOA_BEDROCK_API_KEY"):
            kwargs["bedrock_api_key"] = os.environ["STOA_BEDROCK_API_KEY"]
    elif provider == "openai":
        kwargs["openai_api_key"] = os.environ.get("STOA_OPENAI_API_KEY", "")
    elif provider == "google":
        kwargs["google_api_key"] = os.environ.get("STOA_GOOGLE_API_KEY", "")
    elif provider == "anthropic":
        kwargs["anthropic_api_key"] = os.environ.get("STOA_ANTHROPIC_API_KEY", "")
        # embedder: Bedrock Titan via a region, or an explicit STOA_MODEL_EMBED
        if os.environ.get("STOA_AWS_REGION"):
            kwargs["aws_region"] = os.environ["STOA_AWS_REGION"]
        if os.environ.get("STOA_MODEL_EMBED"):
            kwargs["model_embed"] = os.environ["STOA_MODEL_EMBED"]
    elif provider == "ollama":
        if os.environ.get("STOA_OLLAMA_BASE_URL"):
            kwargs["ollama_base_url"] = os.environ["STOA_OLLAMA_BASE_URL"]
    return Settings(**kwargs)


def _creds_from(settings: Settings) -> dict:
    return {k: v for k, v in {
        "aws_region": settings.aws_region,
        "openai_api_key": settings.openai_api_key,
        "anthropic_api_key": settings.anthropic_api_key,
        "google_api_key": settings.google_api_key,
        "bedrock_api_key": settings.bedrock_api_key,
        "ollama_base_url": settings.ollama_base_url,
    }.items() if v}


def _construct_check(res: Result, settings: Settings) -> bool:
    """Always-run, zero-network: does the provider build without raising? Returns True on success."""
    try:
        llm = get_llm(settings)
        res.construct = f"OK ({type(llm).__name__})"
        return True
    except Exception as exc:  # noqa: BLE001 — surface the actionable message the engine raises
        res.construct = f"FAILED: {exc}"
        res.status = "FAIL"
        return False


def _live_probe(res: Result, settings: Settings) -> None:
    """Run the live chat + embedding probes via validate_provider and record timing + status."""
    cfg = resolve_model_config(settings)
    creds = _creds_from(settings)
    chat_model = cfg.model_for(Task.CHAT)
    embed_model = cfg.model_for(Task.EMBED)
    # Fail-closed egress-lock (default-off): thread the deployment boundary into validate_provider so
    # its dispatch-level guard refuses an off-boundary "ping" probe — this CLI bypasses the runtime
    # route gate, so the boundary must ride the call itself. Empty allowlist → probes exactly as today.
    allow = allowed_prefixes(settings)

    if settings.llm_provider == "ollama":
        # Ollama's validate is a single reachability probe (returns the live model list), not a
        # per-mode call — one probe covers both chat + embedding availability.
        t0 = time.perf_counter()
        ok, msg, models = validate_provider(provider="ollama", model=chat_model, mode="chat",
                                            creds=creds, allowed_prefixes=allow)
        dt = (time.perf_counter() - t0) * 1000
        detail = f"{msg} [{dt:.0f}ms]"
        if models:
            detail += f" models={models[:5]}"
        res.chat = ("OK — " if ok else "FAILED — ") + detail
        res.embed = "covered by the reachability probe above"
        res.status = "PASS" if ok else "FAIL"
        return

    # Paid providers: a tiny real chat + a tiny real embedding.
    ok_all = True
    for mode, model, attr in (("chat", chat_model, "chat"), ("embedding", embed_model, "embed")):
        t0 = time.perf_counter()
        ok, msg, _ = validate_provider(provider=settings.llm_provider, model=model, mode=mode,
                                       creds=creds, allowed_prefixes=allow)
        dt = (time.perf_counter() - t0) * 1000
        detail = f"{model}  {msg} [{dt:.0f}ms]"
        setattr(res, attr, ("OK — " if ok else "FAILED — ") + detail)
        ok_all = ok_all and ok
    res.status = "PASS" if ok_all else "FAIL"


def _fake_check(res: Result) -> None:
    """The `fake` provider: construct + exercise the deterministic stub (no network)."""
    settings = _settings_for("fake")
    if not _construct_check(res, settings):
        return
    llm = get_llm(settings)
    vec = llm.embed("ping")
    txt = llm.complete("ping")  # scripted-empty FakeLLM → "" is expected + fine
    ok = isinstance(vec, list) and len(vec) > 0 and isinstance(txt, str)
    res.chat = f"OK — stub complete() returned str(len={len(txt)})"
    res.embed = f"OK — stub embed() returned {len(vec)}-dim vector"
    res.status = "PASS" if ok else "FAIL"


def _run_e2e(res: Result, settings: Settings) -> None:
    """Optional: a real ingest + ask of a fixture doc, asserting a non-empty CITED answer. Creates a
    throwaway brain and deletes it afterwards. Best-effort: a DB failure is reported, not fatal."""
    import uuid
    from stoa.db import make_session_factory, session_scope
    from stoa.repository import create_brain
    from stoa.models import Brain
    from stoa.providers.models import default_embedder
    from stoa.providers.document import get_converter
    from stoa.providers.storage import get_storage
    from stoa.ingest.pipeline import ingest
    from stoa.retrieval.pipeline import answer as run_answer
    from sqlalchemy import delete

    fixture = (
        "Ada Lovelace was a 19th-century mathematician who wrote the first published algorithm "
        "intended for Charles Babbage's Analytical Engine. She is regarded as the first computer "
        "programmer. Grace Hopper, a 20th-century computer scientist, popularized the term "
        "'debugging' after removing a moth from a relay in the Harvard Mark II."
    ).encode()

    try:
        factory = make_session_factory(settings)
        model, dim = default_embedder(settings)
        brain_id = None
        with session_scope(factory) as s:
            brain = create_brain(s, name=f"vp-e2e-{settings.llm_provider}",
                                 description="throwaway provider-validation brain",
                                 embed_model_id=model, embed_dim=dim)
            s.flush()
            brain_id = brain.id
            t0 = time.perf_counter()
            ingest(session=s, settings=settings, storage=get_storage(settings),
                   converter=get_converter(settings), llm=get_llm(settings),
                   brain_id=brain_id, filename="fixture.txt", raw_bytes=fixture,
                   context_note="provider validation fixture", denoise=True, mode="auto")
            ing_ms = (time.perf_counter() - t0) * 1000
            t1 = time.perf_counter()
            chat = run_answer(session=s, settings=settings, llm=get_llm(settings),
                              brain_ids=[brain_id], question="Who wrote the first algorithm?")
            ask_ms = (time.perf_counter() - t1) * 1000
        # cleanup (own session so it runs even if the answer was weak)
        with session_scope(factory) as s:
            s.execute(delete(Brain).where(Brain.id == brain_id))

        text = (chat.text or "").strip()
        n_cites = len(chat.citations or [])
        ok = len(text) > 0 and n_cites > 0
        res.e2e = (("OK" if ok else "WEAK") +
                   f" — ingest {ing_ms:.0f}ms, ask {ask_ms:.0f}ms, "
                   f"answer_len={len(text)}, citations={n_cites}")
        if not ok:
            res.status = "FAIL"
            res.notes.append("e2e produced an empty or uncited answer")
    except Exception as exc:  # noqa: BLE001 — DB unreachable / migration drift etc.
        res.e2e = f"SKIPPED — {type(exc).__name__}: {str(exc)[:120]}"
        res.notes.append("e2e skipped (see detail); provide a reachable STOA_DATABASE_URL to run it")


def _skip(res: Result, why: str, cmd: str) -> None:
    res.status = "SKIP"
    res.notes.append(why)
    res.hint = cmd


def main() -> int:
    run_e2e = os.environ.get("RUN_PROVIDER_E2E") == "1"
    print(BOLD("stoa provider validation harness"))
    print(f"  construct-check: always   live-probe: when creds present   e2e: "
          f"{'ON (RUN_PROVIDER_E2E=1)' if run_e2e else 'off (set RUN_PROVIDER_E2E=1)'}")
    print()

    results: list[Result] = []

    # --- fake (always) ---
    r = Result("fake")
    _fake_check(r)
    results.append(r)

    # --- bedrock ---
    r = Result("bedrock")
    settings = _settings_for("bedrock")
    if _construct_check(r, settings):
        if _bedrock_creds_present():
            profile = os.environ.get("AWS_PROFILE") or "default"
            r.notes.append(f"AWS profile '{profile}', region {settings.aws_region}")
            _live_probe(r, settings)
            if r.status == "PASS" and run_e2e:
                _run_e2e(r, settings)
        else:
            _skip(r, "no AWS credential chain / STOA_BEDROCK_API_KEY",
                  "AWS_PROFILE=default STOA_AWS_REGION=us-west-2 python oss/scripts/validate_providers.py")
    results.append(r)

    # --- openai ---
    r = Result("openai")
    settings = _settings_for("openai")
    if _construct_check(r, settings):
        if settings.openai_api_key:
            _live_probe(r, settings)
            if r.status == "PASS" and run_e2e:
                _run_e2e(r, settings)
        else:
            _skip(r, "STOA_OPENAI_API_KEY not set",
                  "STOA_OPENAI_API_KEY=sk-... python oss/scripts/validate_providers.py")
    results.append(r)

    # --- anthropic ---
    r = Result("anthropic")
    has_key = bool(os.environ.get("STOA_ANTHROPIC_API_KEY"))
    has_embedder = bool(os.environ.get("STOA_AWS_REGION") or os.environ.get("STOA_MODEL_EMBED"))
    settings = _settings_for("anthropic")
    if not has_key:
        # Skip the construct check when there's no key (it would fail on the missing embedder and
        # look like a FAIL). Report a clean SKIP with the full morning command (key + embedder).
        r.construct = "not checked (no key)"
        _skip(r, "STOA_ANTHROPIC_API_KEY not set (also needs an embedder — Anthropic has no embeddings API)",
              "STOA_ANTHROPIC_API_KEY=sk-ant-... STOA_AWS_REGION=us-west-2 python oss/scripts/validate_providers.py")
    else:
        if not has_embedder:
            r.notes.append("Anthropic has no embeddings API — set STOA_AWS_REGION (Bedrock Titan) "
                           "or STOA_MODEL_EMBED")
        if _construct_check(r, settings):  # will FAIL loudly here if key set but no embedder
            _live_probe(r, settings)
            if r.status == "PASS" and run_e2e:
                _run_e2e(r, settings)
    results.append(r)

    # --- google ---
    r = Result("google")
    settings = _settings_for("google")
    if _construct_check(r, settings):
        if settings.google_api_key:
            _live_probe(r, settings)
            if r.status == "PASS" and run_e2e:
                _run_e2e(r, settings)
        else:
            _skip(r, "STOA_GOOGLE_API_KEY not set",
                  "STOA_GOOGLE_API_KEY=... python oss/scripts/validate_providers.py")
    results.append(r)

    # --- ollama ---
    r = Result("ollama")
    settings = _settings_for("ollama")
    if _construct_check(r, settings):
        reachable, where = _ollama_reachable()
        if reachable:
            r.notes.append(f"probing {where}")
            _live_probe(r, settings)
            if r.status == "PASS" and run_e2e:
                _run_e2e(r, settings)
        else:
            _skip(r, "no Ollama at localhost:11434 and STOA_OLLAMA_BASE_URL unset",
                  "STOA_OLLAMA_BASE_URL=http://localhost:11434 python oss/scripts/validate_providers.py")
    results.append(r)

    # --- report ---------------------------------------------------------------------------------
    print(BOLD("Results"))
    tag = {"PASS": GREEN("PASS"), "SKIP": YELLOW("SKIP"), "FAIL": RED("FAIL")}
    for r in results:
        print(f"  {tag[r.status]}  {BOLD(r.provider)}")
        if r.construct:
            print(f"        construct : {r.construct}")
        if r.chat:
            print(f"        chat      : {r.chat}")
        if r.embed:
            print(f"        embedding : {r.embed}")
        if r.e2e:
            print(f"        e2e       : {r.e2e}")
        for n in r.notes:
            print(f"        note      : {n}")
        if r.status == "SKIP" and r.hint:
            print(f"        to validate: {r.hint}")
    print()

    n_pass = sum(1 for r in results if r.status == "PASS")
    n_skip = sum(1 for r in results if r.status == "SKIP")
    n_fail = sum(1 for r in results if r.status == "FAIL")
    summary = f"{n_pass} PASS, {n_skip} SKIP, {n_fail} FAIL"
    print(BOLD("Summary: ") + (GREEN(summary) if n_fail == 0 else RED(summary)))
    if n_fail:
        print(RED("  A configured provider does not work — this blocks the release. See FAIL detail above."))
    return 1 if n_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
