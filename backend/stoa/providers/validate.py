"""Validate a provider configuration and confirm the credentials + chosen model are reachable.
For the paid providers (bedrock/openai/anthropic) this is ONE tiny real call (a short completion or
a single embedding) via the existing sync LiteLLMProvider path + Phase-1 error mapping, so a failure
is a typed, friendly message rather than a raw stack trace. For OLLAMA it is instead a direct
`GET /api/tags` reachability probe (no LiteLLMProvider completion) — that returns the live model list
AND distinguishes 'reached but not an Ollama server' from genuine unreachability. The only place that
calls out to a provider for validation."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

import httpx

from stoa.providers.egress_lock import EgressLockError
from stoa.providers.errors import ProviderError
from stoa.providers.llm import LiteLLMProvider
from stoa.providers.models import ModelConfig, Task

_OLLAMA_PROBE_TIMEOUT = 5.0  # fast-fail so the Settings auto-probe never hangs the drawer
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
# Cloud instance-metadata addresses that aren't in the link-local range `is_link_local` catches —
# AWS's IPv6 IMDS (fd00:ec2::254) is unique-local, not link-local. Listed explicitly (normalized via
# ip_address) so it's blocked without blanket-blocking all unique-local IPv6 (a legit private box).
_METADATA_IPS = frozenset(str(ipaddress.ip_address(ip)) for ip in ("fd00:ec2::254",))


def _ssrf_guard(base: str) -> str | None:
    """Reject an Ollama base URL that would turn the probe into a Server-Side Request Forgery into
    the CLOUD METADATA range. `_probe_ollama` makes the *server* fetch a user-supplied URL, so an
    attacker who reached it could point us at the instance-metadata endpoint (AWS IMDS
    169.254.169.254, ECS container-creds 169.254.170.2) and read the task role's credentials. We
    block by RESOLVED IP (so a hostname pointing at metadata is caught too, and a '#'/'?' path trick
    can't bypass — we validate the host, not the path) but ONLY the link-local range: loopback and
    private (RFC1918) targets stay ALLOWED on purpose, because a self-hosted stoa legitimately points
    Ollama at localhost, a private-IP GPU box, or a tunnel (the self-host-any-provider goal). Also
    require an http(s) scheme (no file://, gopher://, …). Returns an error message if blocked, else
    None. Fail-CLOSED on a resolution error only for a host that *looks* like a bare metadata IP; an
    ordinary DNS miss is left to the httpx call so the user still gets the friendly 'couldn't reach'.
    """
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https"):
        return ("Ollama server URL must start with http:// or https:// "
                f"(got '{parts.scheme or base}').")
    host = (parts.hostname or "").strip("[]")
    if not host:
        return "Ollama server URL is missing a host."
    # Collect the candidate IPs: the literal host if it's already an IP, else every DNS answer.
    candidates: list[str] = []
    try:
        candidates.append(str(ipaddress.ip_address(host)))
    except ValueError:
        try:
            candidates = [ai[4][0] for ai in socket.getaddrinfo(host, parts.port or 80)]
        except OSError:
            return None  # can't resolve → not our metadata concern; let httpx report unreachable
    for ip in candidates:
        try:
            parsed = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if parsed.is_link_local or str(parsed) in _METADATA_IPS:
            return ("That address is not allowed — it's the cloud instance-metadata range, "
                    "which stoa blocks to prevent credential exfiltration. Point Ollama at its "
                    "real host (localhost, a private-network IP, or a public URL).")
    return None


def _probe_ollama(base_url: str) -> tuple[bool, str, list[str] | None]:
    """Reachability + live model list via Ollama's GET /api/tags. Honest states only: a 200 with a
    well-formed Ollama body (even with zero models) is 'connected'; a 200 that isn't Ollama's model
    list is 'reached but not Ollama'; a connection failure/non-2xx is 'can't connect' with an
    actionable message. No redirect-following (SSRF guard). Never raises — maps every failure to a
    friendly message."""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return False, "Enter your Ollama server URL first (e.g. http://localhost:11434).", None
    blocked = _ssrf_guard(base)
    if blocked:
        return False, blocked, None
    url = f"{base}/api/tags"
    try:
        resp = httpx.get(url, timeout=_OLLAMA_PROBE_TIMEOUT, follow_redirects=False)
        resp.raise_for_status()
    except Exception:  # noqa: BLE001 — never leak a raw trace; map to an actionable message
        host = (urlsplit(base).hostname or "").lower()
        is_local = host in _LOCAL_HOSTS
        hint = (" If stoa runs in Docker, localhost is the container — use "
                "http://host.docker.internal:11434 (macOS/Windows) or your host IP. "
                "Make sure 'ollama serve' is running." if is_local else
                " Check the URL is correct and the server is reachable from stoa.")
        return False, f"Couldn't reach Ollama at {base}.{hint}", None
    # Reached (2xx). If the body isn't Ollama's JSON model list the server ISN'T Ollama — say so
    # plainly rather than sending the operator down the connectivity/Docker path.
    try:
        data = resp.json()
    except ValueError:
        return False, f"Reached {base} but it didn't return Ollama's model list — is this really an Ollama server?", None
    if not isinstance(data, dict):
        return False, f"Reached {base} but got an unexpected response — is this really an Ollama server?", None
    # Degrade gracefully on a partially-malformed list: keep valid entries, drop the junk.
    models = [m["name"] for m in data.get("models", [])
              if isinstance(m, dict) and m.get("name")]
    if models:
        return True, f"Connected — {len(models)} models available.", models
    return True, "Connected — reachable, but 0 models are pulled. Run e.g. 'ollama pull qwen3:8b'.", []


def validate_provider(*, provider: str, model: str, mode: str, creds: dict,
                      allowed_prefixes: tuple[str, ...] = ()
                      ) -> tuple[bool, str, list[str] | None]:
    """Return (ok, message, models). `models` is the live model list when we can enumerate it
    (Ollama), else None. mode is 'chat' or 'embedding'. `creds` carries any of aws_region /
    openai_api_key / anthropic_api_key / google_api_key / bedrock_api_key / ollama_base_url.

    `allowed_prefixes` is the fail-closed egress-lock boundary (default `()` = feature OFF → probes
    exactly as today, byte-identical). It is stamped onto the ModelConfig so the dispatch-level
    `_assert_egress` in LiteLLMProvider refuses an off-boundary `complete`/`embed` probe BEFORE any
    litellm call — regardless of caller (the runtime route OR the operator CLI), so this "ping" can't
    egress off-boundary under a locked deployment. Surfaced as a clean ok=False (never a raw trace)."""
    if provider == "ollama":
        return _probe_ollama(creds.get("ollama_base_url") or "")
    cfg = ModelConfig(
        models={t: model for t in Task},
        aws_region=creds.get("aws_region") or None,
        openai_api_key=creds.get("openai_api_key") or None,
        anthropic_api_key=creds.get("anthropic_api_key") or None,
        google_api_key=creds.get("google_api_key") or None,
        ollama_base_url=creds.get("ollama_base_url") or None,
        bedrock_api_key=creds.get("bedrock_api_key") or None,
        allowed_prefixes=allowed_prefixes,
    )
    llm = LiteLLMProvider(cfg)
    try:
        if mode == "embedding":
            llm.embed("ping")
        else:
            llm.complete("ping")
        return True, "Connected — reachable.", None
    except EgressLockError as exc:
        # Fail-closed egress-lock refused the probe pre-dispatch (no litellm call happened). Surface the
        # boundary message as ok=False — a controlled refusal, not a validation crash (CLI-safe too).
        return False, str(exc), None
    except ProviderError as exc:
        return False, str(exc), None
    except Exception as exc:  # noqa: BLE001 — never leak a raw trace from validation
        return False, f"Couldn't validate {provider}: {exc}", None
