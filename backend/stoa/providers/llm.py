import copy
import hashlib
import json
import logging
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import replace

import litellm

from stoa.api.spend import SpendContext, check_spend
from stoa.config import Settings
from stoa.eval.usage import UsageRecord, record_usage, usage_listening
from stoa.providers.egress_lock import assert_allowed
from stoa.providers.errors import map_litellm_exception, ProviderConfigError
from stoa.tokens import count_tokens
from stoa.providers.models import ModelConfig, Task

# Don't let litellm raise on params a given provider doesn't support — drop them instead.
litellm.drop_params = True

log = logging.getLogger(__name__)

# Where a real Ollama call points when the operator configured NO base URL (config default is "" —
# an empty URL means 'not configured', so Ollama isn't shown as a set-up provider). The fallback
# lives HERE at the call site, not in config, so that "not configured" invariant is preserved AND
# Ollama still works with nothing set.
#
# The fallback is Docker-AWARE. Inside the `docker compose up` container, `localhost` is the
# container itself — the host's Ollama (the normal case: you run `ollama serve` on your laptop) is
# NOT reachable at localhost. Docker Desktop (macOS/Windows) — and native Linux Docker via the
# compose `extra_hosts: host.docker.internal:host-gateway` mapping — exposes the host at
# host.docker.internal, so that is the correct fallback in a container. This makes `docker compose
# up` + STOA_LLM_PROVIDER=ollama "just work" with nothing else set. On bare metal the fallback stays
# localhost. An explicit STOA_OLLAMA_BASE_URL always WINS (this is only the empty-value fallback).
_LOCALHOST_OLLAMA_URL = "http://localhost:11434"
_DOCKER_OLLAMA_URL = "http://host.docker.internal:11434"

# Model-id prefixes for GENUINELY-LOCAL models — they run on the user's OWN box (Ollama, or the bundled
# fastembed ONNX embedder) and read NO ambient credential: no provider API-key env var (OPENAI_API_KEY/…)
# AND no cloud credential chain. They are therefore the ONE exemption from the fail-closed no-env-key guard
# (`_assert_key_present`). EVERY non-local provider — openai/anthropic/gemini AND bedrock (default AWS
# credential chain = stoa's IAM bill) AND groq/mistral/azure/vertex_ai/cohere/deepseek/… AND a BARE id
# (litellm routes it to openai + reads OPENAI_API_KEY) — reaches SOME ambient credential, so the guard is
# FAIL-CLOSED (it refuses any such slot that carries no explicit key), not a positive allowlist. A
# positive allowlist ("only these providers can leak") was the C1 money-leak hole: bedrock/groq/… bypassed
# it and silently dispatched on stoa's credentials (red-team finding).
_LOCAL_MODEL_PREFIXES = ("ollama/", "ollama_chat/", "local/")


def _is_local_model(model: str) -> bool:
    """True for a genuinely-local model id (an ollama/ollama_chat/local prefix, or the bare `local`
    sentinel) — one that runs on the user's own box and reads no ambient cloud/API credential. These are
    the ONLY models exempt from the fail-closed no-env-key guard."""
    return model == "local" or model.startswith(_LOCAL_MODEL_PREFIXES)


def _in_docker_container() -> bool:
    """True when the process runs inside a Docker container. Docker writes /.dockerenv into every
    container it starts — the standard, dependency-free marker (no env var to set, no daemon to
    query). Used only to pick the Ollama fallback endpoint, never a user-facing truth claim."""
    return os.path.exists("/.dockerenv")


def _default_ollama_base_url() -> str:
    """The fallback Ollama endpoint used ONLY when Ollama is selected but no explicit
    STOA_OLLAMA_BASE_URL is set: host.docker.internal inside a container, localhost on bare metal."""
    return _DOCKER_OLLAMA_URL if _in_docker_container() else _LOCALHOST_OLLAMA_URL


def _strip_code_fence(raw: str) -> str:
    """Strip a leading ```/```json fence and trailing ``` from a text completion, so a model that
    wraps its JSON in a markdown fence still parses. No-op when there is no fence."""
    s = raw.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else s
        if s.endswith("```"):
            s = s[: s.rfind("```")]
    return s.strip()


# Substrings that identify a litellm/provider 400 as a REQUEST-SHAPE / param rejection (as opposed to
# a content-length, content-policy, or other legitimate 400). Only these trigger the one-shot
# fallback to the other structured-output mode (red-team fix 2). Matched case-insensitively.
# The `output_config` / `extra inputs are not permitted` pair is the Bedrock Converse structured-output
# rejection (BUG-1): litellm emits an `output_config` field the Bedrock API rejects as an unexpected
# input — a shape/param 400 by definition, so the json_schema→function fallback must fire on it.
_SHAPE_REJECTION_SIGNATURES = (
    "response_format", "json_schema", "response schema", "structured output",
    "function tool", "tool_choice", "tools are not supported", "tools with reasoning",
    "reasoning_effort",
    "output_config", "extra inputs are not permitted",
)


def _is_shape_rejection(exc: BaseException) -> bool:
    """True when `exc` is a 400 whose message names a structured-output shape/param that the model
    doesn't accept (so we can retry the OTHER mode once). Scoped to 400s so a 401/404/429/5xx never
    triggers a pointless shape-swap. A non-4xx with no status is treated as non-shape."""
    status = getattr(exc, "status_code", None)
    if status is not None and status != 400:
        return False
    text = str(exc).lower()
    if status is None and "400" not in text and "badrequest" not in type(exc).__name__.lower():
        return False
    return any(sig in text for sig in _SHAPE_REJECTION_SIGNATURES)


def _read_structured_result(resp) -> dict:
    """Parse a structured-output response into a dict. Reads message.content first (where OpenAI
    native strict outputs AND litellm's json_mode conversion for Anthropic/Bedrock land the JSON),
    then falls back to a tool_call's function.arguments (a provider/version that returns a tool call
    instead). Raises ValueError — never AttributeError — on a None/refused/empty payload, so the
    caller's repair-retry engages (red-team BUG A). Tolerates a ```json fence around the content."""
    message = resp.choices[0].message
    content = getattr(message, "content", None)
    if content:                                  # guard None/empty BEFORE _strip_code_fence(None)
        try:
            return json.loads(_strip_code_fence(content))
        except (json.JSONDecodeError, TypeError) as e:
            raise ValueError(f"structured output was not valid JSON: {e}") from e
    tool_calls = getattr(message, "tool_calls", None) or []
    if tool_calls:
        args = tool_calls[0].function.arguments
        try:
            return json.loads(args) if isinstance(args, str) else args
        except (json.JSONDecodeError, TypeError) as e:
            raise ValueError(f"structured tool-call arguments were not valid JSON: {e}") from e
    raise ValueError("model returned no structured output (empty content and no tool call — "
                     "possibly a refusal)")


class LLMProvider(ABC):
    @abstractmethod
    def stream(self, prompt: str) -> Iterator[str]:
        """Yield text deltas as the model generates them."""

    def complete(self, prompt: str) -> str:
        """Blocking completion — the full text. Default drains stream()."""
        return "".join(self.stream(prompt))

    def complete_structured(self, prompt: str, *, schema: dict, tool_name: str) -> dict:
        """Return a JSON object validated to `schema`. Raises ValueError if the model's output is not
        valid JSON (callers may repair-retry). This default impl is text-based (for providers without
        tool/response-schema support, e.g. FakeLLM); LiteLLMProvider overrides it with per-model
        request-shaping — strict `response_format` json_schema where supported (OpenAI incl. the
        gpt-5.6 reasoning family, Anthropic-direct), else forced tool-calling. NOTE (BUG-1):
        strict json_schema IS rejected by Bedrock Claude — current litellm sends an `output_config`
        field the Bedrock API refuses ("Extra inputs are not permitted") — so the gate routes Bedrock
        Claude to forced tool-calling instead.

        Tolerates a ```json … ``` code fence around the JSON: some non-tool-calling models wrap
        their output that way, so the text fallback strips it before parsing."""
        raw = _strip_code_fence(self.complete(prompt))
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError) as e:
            raise ValueError(f"structured output was not valid JSON: {e}") from e

    def complete_cached(self, *, document: str, instruction: str) -> str:
        """Completion over a large stable `document` (cacheable prefix) + a small `instruction`
        suffix. Used by Contextual Retrieval to situate each chunk against its document while reusing
        a prompt cache. Default impl concatenates and calls complete() (no caching); providers that
        support prompt caching override to mark the document as a cached prefix."""
        return self.complete(f"{document}\n\n{instruction}")

    @abstractmethod
    def embed(self, text: str) -> list[float]:
        """Return an embedding vector for the text."""

    @property
    @abstractmethod
    def inference_model_id(self) -> str:
        """Identifier of the model used by complete()/stream() — for display."""

    @property
    @abstractmethod
    def embedding_model_id(self) -> str:
        """Identifier of the model used by embed() — for display."""

    def for_task(self, task: "Task") -> "LLMProvider":
        """Return a provider bound to the model this provider uses for `task`. The default
        impl returns self (single-model providers); multi-model providers override it."""
        return self

    def for_embedder(self, embed_model_id: str | None) -> "LLMProvider":
        """Return a provider whose embed() uses `embed_model_id` (a litellm model string) instead
        of the configured default. None = keep the default. The default impl returns self
        (single-model providers like FakeLLM embed identically regardless of model)."""
        return self

    def with_task_overrides(self, overrides: "dict[Task, str]") -> "LLMProvider":
        """Return a provider whose per-task model map has `overrides` merged over it (used for
        per-brain inference overrides). The default impl returns self (single-model providers)."""
        return self


class FakeLLM(LLMProvider):
    """Deterministic provider for tests. stream() replays scripted responses as word
    chunks; complete() is derived from the base (joins stream()); embed() hashes text
    into a fixed-dimension vector (stable per text)."""

    def __init__(self, responses: list[str], embed_dim: int = 1024):
        self._responses = responses
        self._embed_dim = embed_dim
        self._i = 0

    def _next_response(self) -> str:
        if not self._responses:
            return ""
        resp = self._responses[self._i % len(self._responses)]
        self._i += 1
        return resp

    def stream(self, prompt: str) -> Iterator[str]:
        # Split into word+trailing-whitespace chunks so "".join(stream()) == the scripted
        # response exactly (lossless), while still emitting multiple deltas like a real stream.
        resp = self._next_response()
        for chunk in re.findall(r"\s*\S+\s*", resp):
            yield chunk

    def complete_cached(self, *, document: str, instruction: str) -> str:
        # Deterministic stub that does NOT consume the scripted stream() queue, so inserting the
        # CONTEXTUALIZE stage never shifts response ordering in existing pipeline tests.
        return f"[ctx] {instruction.strip()[:60]}"

    def embed(self, text: str) -> list[float]:
        out: list[float] = []
        counter = 0
        while len(out) < self._embed_dim:
            h = hashlib.sha256(f"{text}:{counter}".encode()).digest()
            for b in h:
                if len(out) >= self._embed_dim:
                    break
                out.append((b / 255.0) * 2.0 - 1.0)  # in [-1, 1]
            counter += 1
        return out

    @property
    def inference_model_id(self) -> str:
        return "fake-inference"

    @property
    def embedding_model_id(self) -> str:
        return "fake-embedding"


class LiteLLMProvider(LLMProvider):
    """One provider over the litellm SDK for every backend (Bedrock/OpenAI/Anthropic/Ollama).
    Bound to a ModelConfig; `for_task` returns a copy bound to a specific task's model so
    complete()/stream() use that model. embed() always uses the EMBED task model."""

    def __init__(self, config: ModelConfig, task: Task = Task.CHAT,
                 embed_override: str | None = None):
        self._config = config
        self._task = task
        self._embed_override = embed_override

    def _rebind(self, *, config: "ModelConfig | None" = None, task: "Task | None" = None,
                embed_override: str | None = None, _embed_set: bool = False) -> "LiteLLMProvider":
        """Return a copy of THIS provider re-scoped to a task/embedder/config, PRESERVING the concrete
        type + all instance state. An installed per-tenant provider is a
        SUBCLASS carrying tenant/identity/cap state that stamps UsageRecord + gates spend
        ("attribution rides the provider INSTANCE"). The engine re-scopes the provider on EVERY ingest
        stage + retrieval partition (for_task/for_embedder/with_task_overrides), so if these rebuilt the
        BASE class (the old `return LiteLLMProvider(...)`) the subclass — and its tenant/cap —
        would be silently stripped before reaching a dispatch method, defeating the seam's whole thesis.
        `copy.copy` keeps `type(self)` + copies the subclass's extra attrs; we then override only the
        scope fields. It makes no assumption about the subclass __init__ signature."""
        clone = copy.copy(self)
        if config is not None:
            clone._config = config
        if task is not None:
            clone._task = task
        if _embed_set:
            clone._embed_override = embed_override
        return clone

    def for_task(self, task: Task) -> "LiteLLMProvider":
        return self._rebind(task=task)

    def for_embedder(self, embed_model_id: str | None) -> "LiteLLMProvider":
        return self._rebind(embed_override=embed_model_id, _embed_set=True)

    def with_task_overrides(self, overrides: dict[Task, str]) -> "LiteLLMProvider":
        if not overrides:
            return self
        merged = {**self._config.models, **overrides}
        new_cfg = replace(self._config, models=merged)
        return self._rebind(config=new_cfg)

    def _params_for(self, model: str) -> dict:
        params: dict = {}
        # Ollama owns its OWN base-url logic (ollama_base_url / localhost fallback) — handled first and
        # returned early so the `api_base` override below NEVER touches it (the seam is "for
        # non-Ollama providers", locked). Byte-identical for Ollama.
        if model.startswith(("ollama/", "ollama_chat/")):
            params["api_base"] = self._config.ollama_base_url or _default_ollama_base_url()
            return params
        if model.startswith("bedrock/") or model.startswith("bedrock_mantle/"):
            if self._config.aws_region:
                params["aws_region_name"] = self._config.aws_region
            if self._config.bedrock_api_key:
                # Bearer-token auth; when absent litellm uses the default AWS credential chain.
                params["aws_bearer_token_bedrock"] = self._config.bedrock_api_key
        elif model.startswith("openai/") and self._config.openai_api_key:
            params["api_key"] = self._config.openai_api_key
        elif model.startswith("anthropic/") and self._config.anthropic_api_key:
            params["api_key"] = self._config.anthropic_api_key
        elif model.startswith("gemini/") and self._config.google_api_key:
            params["api_key"] = self._config.google_api_key
        # Inert, additive: a configured `api_base` overrides the endpoint for these non-Ollama
        # providers ONLY when set (the managed private-inference hook). Default None → the key never
        # appears → byte-identical single-user dispatch. Applied last so it rides whatever the provider needs.
        if self._config.api_base:
            params["api_base"] = self._config.api_base
        return params

    def _provider_of(self, model: str) -> str:
        return model.split("/", 1)[0] if "/" in model else "openai"

    def _base_url_for(self, model: str) -> str | None:
        """The endpoint to name in an 'unreachable' error — only meaningful for Ollama (a local
        base URL). For Bedrock/OpenAI/Anthropic there's no user-set base URL, so return None rather
        than misattributing the Ollama URL to a Bedrock failure."""
        if model.startswith(("ollama/", "ollama_chat/")):
            return self._config.ollama_base_url or _default_ollama_base_url()
        return None

    def _embed_model(self) -> str:
        return self._embed_override or self._config.model_for(Task.EMBED)

    def _check_spend(self) -> None:
        """PRE-call spend-gate chokepoint — the point where "may this call
        spend?" is asked, BEFORE litellm actually calls the model. Distinct from the post-call
        _emit_usage / record_usage (which records usage but can't PREVENT): only a pre-call check can stop a
        runaway loop before the money is spent. Called at the top of every real dispatch method
        (stream/complete/complete_cached/complete_structured/embed) so a hard cap applies to inference
        AND embeddings alike. The context is cap-subject-NEUTRAL: identity/tenant/projected_cost stay
        None here (the engine knows only its own task — same attribution as record_usage), and an
        installed per-tenant provider fills them in; the OSS engine only knows `task`. With NO
        gate installed (self-host) check_spend is a no-op → byte-identical dispatch. An installed gate
        raises SpendExceeded to reject before dispatch."""
        check_spend(SpendContext(identity_id=None, tenant_id=None, task=self._task.value,
                                 projected_cost=None))

    def _assert_egress(self, model: str) -> None:
        """Fail-closed egress-lock (default-off): refuse to dispatch a model whose provider prefix isn't
        on the configured boundary allowlist. No-op when the allowlist is empty (the default) → the
        single-user engine is byte-identical. This is the defense-in-depth backstop BEHIND the per-brain
        /models write-path validation: it catches an off-boundary model string from ANY source (env,
        InstanceSettings, a pre-existing stored per-brain override) BEFORE it reaches litellm. Called at
        the top of each dispatch method OUTSIDE its map_litellm_exception try, so an EgressLockError
        surfaces raw (a controlled boundary refusal) — never masked as a provider error, never — worse —
        a silent data egress. local/ embeds branch away before this (embed()), so an on-CPU embed that
        never leaves the box is not subject to the boundary check."""
        assert_allowed(model, self._config.allowed_prefixes)

    def _would_dispatch_keyless(self, model: str) -> bool:
        """True when the fail-closed no-env-key guard is ARMED (no_env_key_fallback set) AND `model` would
        reach litellm with NO explicit tenant credential attached — i.e. it is not a genuinely-local model
        AND _params_for attaches neither an `api_key` nor a bedrock bearer token (`aws_bearer_token_bedrock`).
        In that state litellm falls back to the operator's AMBIENT credentials: an env API key
        (OPENAI_API_KEY/…) OR, for bedrock, the default AWS credential chain (= stoa's own Bedrock bill) —
        exactly the leak the guard refuses. False (never keyless) when the flag is off → byte-identical
        self-host. Used by `_assert_key_present` at DISPATCH and, at BUILD time, by a pre-flight resolver that
        wants to reject a keyless configuration before work is queued (one predicate, two call sites)."""
        if not self._config.no_env_key_fallback:
            return False
        if _is_local_model(model):
            return False
        params = self._params_for(model)   # mirrors the ACTUAL dispatch's auth attachment
        return "api_key" not in params and "aws_bearer_token_bedrock" not in params

    def _assert_key_present(self, model: str) -> None:
        """Fail-closed no-env-key guard (default OFF via ModelConfig.no_env_key_fallback → byte-identical
        self-host). When ARMED (an installed per-tenant config sets it), REFUSE to dispatch a model that
        would reach litellm with NO explicit tenant credential — one that would otherwise fall back to the
        OPERATOR'S ambient credentials: an env API key (OPENAI_API_KEY/…) OR, for bedrock, the default AWS
        credential chain (= stoa's Bedrock bill). This is FAIL-CLOSED, NOT a positive allowlist: it permits
        ONLY (a) genuinely-local models (ollama/local — no ambient credential) and (b) slots where
        _params_for attaches an explicit credential (api_key, or aws_bearer_token_bedrock for
        bedrock-with-a-key); EVERYTHING else — keyless bedrock/IAM, groq/mistral/azure/vertex_ai/cohere/
        deepseek/…, a bare id — raises. (The old positive allowlist covered only openai/anthropic/gemini, so
        every other provider BYPASSED it and silently dispatched on stoa's credentials — the C1 money-leak
        hole.) Raised as a clean ProviderConfigError (keyless-style nudge) and called at the top of
        each dispatch method OUTSIDE its map_litellm_exception try (mirrors _assert_egress) so the nudge
        surfaces verbatim — never re-wrapped into a generic 'call failed'."""
        if not self._would_dispatch_keyless(model):
            return
        provider = self._provider_of(model)   # bare id → "openai" (litellm's default), else the prefix
        raise ProviderConfigError(
            f"No API key will be attached for provider '{provider}' (model '{model}') and operator-key "
            f"fallback is disabled — this stage would dispatch on the operator's ambient credentials. "
            f"Configure a key for that provider (and use its canonical 'provider/model' id), or route "
            f"this stage to a provider you have a key for.")

    def _usage_attribution(self) -> dict:
        """The tenant/identity attribution fields stamped onto every emitted UsageRecord. Default is
        EMPTY ({}) → tenant_id/identity_id stay None, byte-identical to the single-user engine (the
        engine knows only its own model, never a tenant). An installed per-tenant provider OVERRIDES this
        to stamp its owning tenant, so the always-on usage SINK (and the count-based cap that sums a
        tenant's usage_events) actually attributes + caps the call. Mirrors the reranker seam's
        overridable `_usage_record` hook (attribution rides the provider INSTANCE) — WITHOUT this hook a
        per-tenant subclass could gate spend (`_check_spend`) but its metered rows would be tenant-less
        and DROPPED by the tenant-scoped sink, leaving the cap accumulator empty (a toothless-cap hole)."""
        return {}

    def _emit_usage(self, resp, *, is_embed: bool = False) -> None:
        """Read litellm's usage off a response and emit it to the active meter + the installed sink
        (no-op when neither is active). Fail-open: any missing/garbage field records nothing
        — a usage-reporting gap must never break a real ingest/chat."""
        try:
            usage = getattr(resp, "usage", None)
            if usage is None:
                return
            inp = int(getattr(usage, "prompt_tokens", 0) or 0)
            out = int(getattr(usage, "completion_tokens", 0) or 0)
            if inp == 0 and out == 0:
                return
            # Stamp the model the engine actually used (embed vs inference). Read the
            # map defensively (.get, not model_for) — a missing entry must record model_id=None,
            # never raise into this fail-open emit. tenant/brain/identity come from the attribution HOOK:
            # empty by default (byte-identical), stamped by an installed per-tenant provider.
            if is_embed:
                model_id = self._embed_override or self._config.models.get(Task.EMBED)
            else:
                model_id = self._config.models.get(self._task)
            record_usage(UsageRecord(task=self._task.value,
                                     input_tokens=inp,
                                     output_tokens=0 if is_embed else out,
                                     model_id=model_id,
                                     **self._usage_attribution()))
        except Exception:   # noqa: BLE001 — usage capture must never break the call
            # Fail-open but not silent (module-consistent with the streamed path + record_usage).
            log.warning("usage emit failed; record dropped (task=%s)", self._task.value,
                        exc_info=True)
            return

    def stream(self, prompt: str) -> Iterator[str]:
        # Streamed answers (portal /ask + hosted-MCP stoa_ask) are metered. We emit a UsageRecord
        # AFTER the stream drains — but ONLY when a usage sink is listening
        # (usage_listening()). With no sink the request + loop are byte-identical: no
        # stream_options, no accumulation, no emit — the OSS hot chat path pays nothing, and the eval
        # harness (which installs no sink and counts synthesis output deterministically) can't
        # double-count. The emit is a fail-open side-effect: it must never delay, reorder, drop, or
        # raise into the yielded deltas — a metering gap must not break the user's answer.
        self._check_spend()   # PRE-call spend-gate: reject a capped call before dispatch.
        model = self._config.model_for(self._task)
        self._assert_egress(model)   # fail-closed egress-lock: refuse an off-boundary model pre-dispatch.
        self._assert_key_present(model)  # no operator-env-key fallback (default off → byte-identical).
        listening = usage_listening()
        params = self._params_for(model)
        if listening:
            # Ask litellm/the provider to attach real token counts to the final chunk when it can.
            params = {**params, "stream_options": {"include_usage": True}}
        try:
            resp = litellm.completion(
                model=model, messages=[{"role": "user", "content": prompt}],
                stream=True, **params)
            usage = None
            out_parts: list[str] = []
            for chunk in resp:
                if listening:
                    # A final usage-only chunk (include_usage) carries .usage and often no choices;
                    # capture it defensively without disturbing the delta loop.
                    chunk_usage = getattr(chunk, "usage", None)
                    if chunk_usage is not None:
                        usage = chunk_usage
                choices = getattr(chunk, "choices", None) or []
                delta = choices[0].delta.content if choices else None
                if delta:
                    if listening:
                        out_parts.append(delta)
                    yield delta
        except Exception as exc:  # noqa: BLE001 — map to a typed, message-bearing error
            raise map_litellm_exception(
                exc, provider=self._provider_of(model), model=model,
                base_url=self._base_url_for(model)) from exc
        if listening:
            self._emit_stream_usage(model, prompt, "".join(out_parts), usage)

    def _emit_stream_usage(self, model: str, prompt: str, output_text: str, usage) -> None:
        """Emit a UsageRecord for a drained stream. Prefer litellm's real usage off the final chunk
        (include_usage); when absent, fall back to the offline, model-aware token_counter over the
        prompt + accumulated output. Fail-open: any error here records nothing rather than breaking
        the answer the user already received (the stream has fully yielded by now)."""
        try:
            inp = out = 0
            if usage is not None:
                inp = int(getattr(usage, "prompt_tokens", 0) or 0)
                out = int(getattr(usage, "completion_tokens", 0) or 0)
            # Backfill each side INDEPENDENTLY from the offline model-aware counter: a partial usage
            # chunk (e.g. prompt_tokens set, completion_tokens=0) must not under-bill the side it
            # omitted — the prompt + accumulated output are in hand. token_counter never hits the
            # network and is only consulted for a side the provider didn't report.
            if inp == 0:
                inp = count_tokens(prompt, model)
            if out == 0:
                out = count_tokens(output_text, model)
            if inp == 0 and out == 0:
                return
            # `model` is the resolved id we actually streamed from — stamp it. tenant/identity come from
            # the attribution HOOK (empty by default → byte-identical; a per-tenant provider stamps the
            # owning tenant so this streamed 'question' is metered + counted toward the cap).
            record_usage(UsageRecord(task=self._task.value,
                                     input_tokens=inp, output_tokens=out, model_id=model,
                                     **self._usage_attribution()))
        except Exception:   # noqa: BLE001 — metering must never break the streamed answer
            # Fail-open but not silent: the answer has fully streamed to the user, so a metering
            # failure here (e.g. token_counter throwing) must not raise — but log it so a broken
            # billing path on the streamed hot path is detectable (repo "no silent failures" rule).
            log.warning("streamed usage emit failed; record dropped (model=%s)", model,
                        exc_info=True)
            return

    def complete_structured(self, prompt: str, *, schema: dict, tool_name: str) -> dict:
        """Structured JSON output for EXTRACT/DESCRIBE. Picks the request SHAPE per model via
        structured_output_mode: strict `response_format` json_schema for providers that support it
        (OpenAI incl. the gpt-5.6 reasoning family, Anthropic-direct), else the legacy forced
        function-tool call (Ollama/weak-local AND Bedrock Claude — whose json_schema `output_config`
        shape Bedrock rejects, BUG-1). The MODEL the user chose is unchanged — only the transport shape
        differs (invisible plumbing, UX-first).

        Robustness (red-team fixes): the result-read prefers message.content and falls back to a
        tool_call's arguments, raising ValueError (NOT AttributeError) on a missing/refused payload so
        extract.py's repair-retry engages; and a runtime shape-rejection (a 400 naming
        tools/response_format/reasoning) falls back ONCE to the other mode with a logged WARNING (never
        silent), so a wrong gate decision degrades instead of hard-failing ingest."""
        self._check_spend()   # PRE-call spend-gate: reject a capped call before dispatch.
        model = self._config.model_for(self._task)
        self._assert_egress(model)   # fail-closed egress-lock: refuse an off-boundary model pre-dispatch.
        self._assert_key_present(model)  # no operator-env-key fallback (default off → byte-identical).
        from stoa.providers.capabilities import structured_output_mode
        mode = structured_output_mode(
            model, override=getattr(self._config, "structured_mode_override", None))
        try:
            return self._structured_once(model, prompt, schema, tool_name, mode)
        except ValueError:
            raise   # a parse/empty-payload slip — let the caller repair-retry (never map/mask it)
        except Exception as exc:  # noqa: BLE001
            if _is_shape_rejection(exc):
                other = "function" if mode == "json_schema" else "json_schema"
                log.warning(
                    "structured output: %s mode rejected by model %s as a shape/param 400 — "
                    "falling back ONCE to %s (not silent; the chosen model is unchanged).",
                    mode, model, other)
                try:
                    return self._structured_once(model, prompt, schema, tool_name, other)
                except ValueError:
                    raise
                except Exception as exc2:  # noqa: BLE001 — the fallback also failed; map + raise
                    raise map_litellm_exception(
                        exc2, provider=self._provider_of(model), model=model,
                        base_url=self._base_url_for(model)) from exc2
            raise map_litellm_exception(
                exc, provider=self._provider_of(model), model=model,
                base_url=self._base_url_for(model)) from exc

    def _structured_once(self, model: str, prompt: str, schema: dict, tool_name: str,
                         mode: str) -> dict:
        """Make ONE structured call in `mode` and return the parsed dict. Raises the RAW litellm
        exception on a call failure (so complete_structured can classify a shape rejection), and
        ValueError on a missing/unparseable payload (callers repair-retry)."""
        messages = [{"role": "user", "content": prompt}]
        params = self._params_for(model)
        if mode == "json_schema":
            resp = litellm.completion(
                model=model, messages=messages,
                response_format={"type": "json_schema", "json_schema": {
                    "name": tool_name, "strict": True, "schema": schema}},
                **params)
        else:
            tool = {"type": "function", "function": {
                "name": tool_name,
                "description": "Return the structured result for the requested extraction.",
                "parameters": schema}}
            resp = litellm.completion(
                model=model, messages=messages,
                tools=[tool], tool_choice={"type": "function", "function": {"name": tool_name}},
                **params)
        self._emit_usage(resp)
        return _read_structured_result(resp)

    def complete(self, prompt: str) -> str:
        # Direct (non-streaming) completion so usage can be emitted — the base impl drains stream(),
        # which deliberately emits no usage. Used at ingest by describe/denoise/reconcile, so its
        # tokens must reach the meter (the cost gate checks per-doc ingest tokens). Mirrors
        # complete_cached: same error mapping, same _emit_usage, same .strip() (all callers normalize).
        self._check_spend()   # PRE-call spend-gate: reject a capped call before dispatch.
        model = self._config.model_for(self._task)
        self._assert_egress(model)   # fail-closed egress-lock: refuse an off-boundary model pre-dispatch.
        self._assert_key_present(model)  # no operator-env-key fallback (default off → byte-identical).
        try:
            resp = litellm.completion(
                model=model, messages=[{"role": "user", "content": prompt}],
                **self._params_for(model))
            self._emit_usage(resp)
            return (resp.choices[0].message.content or "").strip()
        except Exception as exc:  # noqa: BLE001 — map to a typed, message-bearing error
            raise map_litellm_exception(
                exc, provider=self._provider_of(model), model=model,
                base_url=self._base_url_for(model)) from exc

    def complete_cached(self, *, document: str, instruction: str) -> str:
        self._check_spend()   # PRE-call spend-gate: reject a capped call before dispatch.
        model = self._config.model_for(self._task)
        self._assert_egress(model)   # fail-closed egress-lock: refuse an off-boundary model pre-dispatch.
        self._assert_key_present(model)  # no operator-env-key fallback (default off → byte-identical).
        # Mark the document block as a cached prefix (litellm passes cache_control to providers that
        # support it — Bedrock prompt caching is GA; others ignore it and just pay full price).
        messages = [
            {"role": "user", "content": [
                {"type": "text", "text": document, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": instruction},
            ]},
        ]
        try:
            resp = litellm.completion(model=model, messages=messages, **self._params_for(model))
            self._emit_usage(resp)
            return (resp.choices[0].message.content or "").strip()
        except Exception as exc:  # noqa: BLE001 — typed, message-bearing
            raise map_litellm_exception(
                exc, provider=self._provider_of(model), model=model,
                base_url=self._base_url_for(model)) from exc

    def embed(self, text: str) -> list[float]:
        model = self._embed_model()
        # A `local/` embed model runs on the bundled fastembed ONNX embedder, NOT litellm
        # (fastembed doesn't ride litellm). Local embeds are FREE (the user's own CPU) → they
        # legitimately skip the pre-call spend gate AND the usage meter, exactly like the local/fake
        # rerankers. Branch BEFORE _check_spend so a capped deployment never charges for a free embed.
        if model.startswith("local/") or model == "local":
            from stoa.providers.local_embedder import get_local_embedder
            return get_local_embedder(model).embed(text)
        # Fail-closed egress-lock: a NON-local embed leaves the box, so it must stay on the boundary.
        # After the local branch (an on-CPU embed never egresses → never checked); before _check_spend.
        self._assert_egress(model)
        self._assert_key_present(model)  # no operator-env-key fallback for a keyed-embed provider.
        # PRE-call spend-gate: embeddings are billable too, so a hard cap applies here
        # as well — reject a capped call before dispatch. Uses the EMBED-task context via self._task
        # (embed() is only ever called on a for_embedder/EMBED-scoped provider by the engine).
        self._check_spend()
        try:
            resp = litellm.embedding(model=model, input=[text],
                                     **self._params_for(model))
            self._emit_usage(resp, is_embed=True)
            return resp["data"][0]["embedding"]
        except Exception as exc:  # noqa: BLE001
            raise map_litellm_exception(
                exc, provider=self._provider_of(model), model=model,
                base_url=self._base_url_for(model)) from exc

    @property
    def inference_model_id(self) -> str:
        return self._config.model_for(self._task)

    @property
    def embedding_model_id(self) -> str:
        return self._embed_model()


def get_llm(settings: Settings) -> LLMProvider:
    """Resolve the configured LLM provider. Delegates to the name-keyed provider REGISTRY
    so a plugin can register another backend without editing the engine; the `fake` short-circuit,
    the embedder guard, and the LiteLLMProvider construction all live in the registry's built-in
    factory now, keeping this path byte-identical to before. An unregistered provider raises a loud,
    actionable ValueError naming the bad value (validation moved off the config Literal)."""
    from stoa.providers.registry import build_llm
    return build_llm(settings)
