"""Reranker seam: a cross-encoder that re-scores (query, chunk) pairs to reorder the fused seed
shortlist. Mirrors the LLMProvider/StorageProvider seams (ABC + concrete backends + a factory).
A reranker is OPTIONAL and FAIL-OPEN — losing it degrades to the RRF order, never breaks an answer.
It is NOT a Task (it's a different model class), so it sits beside the Task taxonomy."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import TYPE_CHECKING

import litellm

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

from stoa.api.spend import SpendContext, check_spend
from stoa.config import Settings
from stoa.eval.usage import UsageRecord, record_usage
from stoa.providers.egress_lock import allowed_prefixes, assert_allowed
from stoa.retrieval.schemas import SeedHit

# Don't let litellm raise on params a given provider doesn't support — drop them instead.
litellm.drop_params = True


class RerankerUnavailable(Exception):
    """The configured reranker can't be used (missing optional dep, unloadable model, bad creds).
    Caught by the pipeline's fail-open wrapper and surfaced as a friendly, actionable note."""


class RerankerProvider(ABC):
    @abstractmethod
    def rerank(self, query: str, hits: list[SeedHit], top_n: int) -> list[SeedHit]:
        """Return the top_n hits re-ordered best-first by (query, hit.text) relevance. Pure: must
        not mutate the input list/items, and must not touch the DB (hit.text carries the chunk text)."""

    @property
    @abstractmethod
    def model_id(self) -> str:
        """Identifier of the reranker model — for the stage record / retrieval_note."""

    @property
    @abstractmethod
    def mode(self) -> str:
        """Short human label of the backend kind: 'local' | 'bedrock' | 'cohere' | ... | 'fake'."""


class FakeReranker(RerankerProvider):
    """Deterministic test backend: reverses the shortlist (so a test can SEE reranking happened),
    then truncates to top_n. Never touches a model or the network."""

    def rerank(self, query: str, hits: list[SeedHit], top_n: int) -> list[SeedHit]:
        return list(reversed(hits))[:top_n]

    @property
    def model_id(self) -> str:
        return "fake-reranker"

    @property
    def mode(self) -> str:
        return "fake"


# The bundled local model (no torch; ~34 MB ONNX cross-encoder). Used when the model id is a bare
# "local" or "local/" with no specific name.
_DEFAULT_LOCAL_MODEL = "ms-marco-MiniLM-L-12-v2"


class LocalReranker(RerankerProvider):
    """FlashRank cross-encoder (ONNX, CPU, no torch). The `flashrank` dep is OPTIONAL and imported
    lazily, so core stoa never imports it; a missing dep / unloadable model raises
    RerankerUnavailable (fail-open). Reads SeedHit.text — no DB hit."""

    def __init__(self, model_id: str):
        self._model_id = model_id                       # e.g. "local/ms-marco-MiniLM-L-12-v2"
        self._model_name = model_id.split("/", 1)[1] if "/" in model_id else _DEFAULT_LOCAL_MODEL
        if not self._model_name:
            self._model_name = _DEFAULT_LOCAL_MODEL
        self._ranker = None                             # built lazily on first rerank()

    def _get_ranker(self):
        if self._ranker is None:
            try:
                from flashrank import Ranker
            except Exception as exc:  # noqa: BLE001 — missing optional dep is the expected failure
                raise RerankerUnavailable(
                    "Local reranking needs the optional 'flashrank' dependency. "
                    "Install it with: pip install 'stoa[reranker-local]'") from exc
            try:
                self._ranker = Ranker(model_name=self._model_name)
            except Exception as exc:  # noqa: BLE001 — unloadable model / weights fetch failure
                raise RerankerUnavailable(
                    f"Could not load local reranker model '{self._model_name}': {exc}") from exc
        return self._ranker

    def rerank(self, query: str, hits: list[SeedHit], top_n: int) -> list[SeedHit]:
        ranker = self._get_ranker()                     # fail-open guard runs first (missing dep ->
        from flashrank import RerankRequest             # RerankerUnavailable), then load the request
        passages = [{"id": i, "text": h.text} for i, h in enumerate(hits)]
        ranked = ranker.rerank(RerankRequest(query=query, passages=passages))
        out: list[SeedHit] = []
        for r in ranked[:top_n]:
            src = hits[r["id"]]
            out.append(src.model_copy(update={"score": float(r["score"])}))
        return out

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def mode(self) -> str:
        return "local"


_HOSTED_TIMEOUT_S = 10.0   # bounded: a slow hosted reranker must not hang an answer


def _expand_bedrock_model(model_id: str, settings: Settings) -> str:
    """LiteLLM's bedrock rerank path wants the FULL foundation-model ARN, not the bare id. Expand
    `bedrock/<short-id>` → `bedrock/arn:aws:bedrock:<region>::foundation-model/<short-id>`. An
    already-ARN string (or non-bedrock model) is returned unchanged."""
    if not model_id.startswith("bedrock/"):
        return model_id
    rest = model_id[len("bedrock/"):]
    if rest.startswith("arn:"):
        return model_id
    region = settings.aws_region or "us-west-2"
    return f"bedrock/arn:aws:bedrock:{region}::foundation-model/{rest}"


class HostedReranker(RerankerProvider):
    """Hosted reranker via LiteLLM's unified rerank() — Bedrock/Cohere/Voyage/Jina behind the same
    provider/model prefix convention as the LLM seam. Reuses the configured Bedrock region/creds.
    Any failure (network, bad creds, throttle) raises RerankerUnavailable (fail-open)."""

    def __init__(self, model_id: str, settings: Settings):
        self._model_id = model_id
        self._settings = settings

    def _params(self, model: str) -> dict:
        params: dict = {}
        if model.startswith("bedrock/"):
            if self._settings.aws_region:
                params["aws_region_name"] = self._settings.aws_region
            if self._settings.bedrock_api_key:
                params["aws_bearer_token_bedrock"] = self._settings.bedrock_api_key
        elif model.startswith("openai/") and self._settings.openai_api_key:
            params["api_key"] = self._settings.openai_api_key
        elif model.startswith("anthropic/") and self._settings.anthropic_api_key:
            params["api_key"] = self._settings.anthropic_api_key
        elif model.startswith("gemini/") and self._settings.google_api_key:
            params["api_key"] = self._settings.google_api_key
        return params

    # ---- Attribution hooks: overridable so a per-tenant subclass can STAMP its owning tenant
    # into the pre-call spend context + the post-call usage record — mirrors the LLM seam's _check_spend
    # riding the provider instance. The DEFAULTS below are today's EXACT values (tenant_id=None,
    # doc-count units), so with no override the engine is BYTE-IDENTICAL. The managed edition installs a
    # TenantStampingReranker(HostedReranker) that overrides ONLY these two methods. -------------------

    def _spend_context(self, docs: list[str]) -> SpendContext:
        """The PRE-call SpendContext for this rerank. Default = today's cap-subject-NEUTRAL context: the
        engine knows only the task ("rerank"); an installed gate fills identity/tenant. Overridable so a
        per-tenant reranker stamps its OWNING tenant — the attribution cap keys on."""
        return SpendContext(identity_id=None, tenant_id=None, task="rerank", projected_cost=None)

    def _usage_record(self, docs: list[str], model_id: str) -> UsageRecord:
        """The POST-call UsageRecord for this rerank. Default = today's exact record: rerank isn't
        token-billed, so the doc count is the natural cost-driver units proxy; tenant/identity None.
        Overridable so a per-tenant reranker stamps its OWNING tenant onto the billed usage."""
        return UsageRecord(task="rerank", input_tokens=len(docs), output_tokens=0, model_id=model_id)

    def rerank(self, query: str, hits: list[SeedHit], top_n: int) -> list[SeedHit]:
        model = _expand_bedrock_model(self._model_id, self._settings)
        # Fail-closed egress-lock (default-off): a hosted rerank sends (query, chunk) pairs off-box, so
        # it must stay on the approved boundary. Checked on the UN-expanded model id (its provider
        # prefix is what the allowlist names) and, like check_spend, OUTSIDE the fail-open try below: an
        # egress-lock refusal is a config/safety boundary, not a provider failure — it must not be
        # fail-open'd into a silent RerankerUnavailable note that then egresses. No-op when the allowlist
        # is empty → byte-identical. (Local/fake rerankers use other classes → never reach this egress.)
        assert_allowed(self._model_id, allowed_prefixes(self._settings))
        docs = [h.text for h in hits]
        # PRE-call spend-gate: a hosted rerank is billable, so a hard cap must reject it BEFORE
        # the call — mirrors the LLM seam's _check_spend. The context comes from the _spend_context
        # HOOK: default = cap-subject-neutral (engine knows only task); an installed
        # per-tenant subclass stamps the owning tenant. Deliberately OUTSIDE the fail-open try: a cap
        # rejection is not a provider failure — never fail-open it into RerankerUnavailable — AND a
        # gate-bug exception must stay loud (fail-closed on the money path), not swallowed into a note.
        check_spend(self._spend_context(docs))
        try:
            resp = litellm.rerank(model=model, query=query, documents=docs, top_n=top_n,
                                  timeout=_HOSTED_TIMEOUT_S, **self._params(model))
            results = resp["results"] if isinstance(resp, dict) else resp.results
            out: list[SeedHit] = []
            for r in results[:top_n]:
                idx = r["index"] if isinstance(r, dict) else r.index
                score = r.get("relevance_score") if isinstance(r, dict) else r.relevance_score
                out.append(hits[idx].model_copy(update={"score": float(score)}))
            # POST-call usage meter via the _usage_record HOOK: default records the doc count
            # (the natural cost driver) with tenant None — no-op with no sink installed (OSS default); an
            # installed per-tenant subclass stamps the owning tenant onto the billed record.
            record_usage(self._usage_record(docs, self._model_id))
            return out
        except Exception as exc:  # noqa: BLE001 — any hosted failure (call OR malformed response) is fail-open
            raise RerankerUnavailable(f"Hosted reranker '{self._model_id}' unavailable: {exc}") from exc

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def mode(self) -> str:
        return self._model_id.split("/", 1)[0] if "/" in self._model_id else "hosted"


def get_reranker(model_id: str | None, settings: Settings) -> RerankerProvider | None:
    """Resolve a reranker model id to a backend by prefix (mirrors the LLM seam's dispatch):
      "" / None              -> None (off; the pipeline does nothing)
      fake LLM provider      -> FakeReranker (test determinism, regardless of id)
      "local/…"              -> LocalReranker (FlashRank)
      "bedrock/…|cohere/…|…" -> HostedReranker (litellm.rerank)
    Pure function of (model_id, settings). Construction is cheap + lazy — LocalReranker doesn't load
    its model until first rerank(), so an unavailable local dep surfaces at call time (fail-open).

    Delegates to the name-keyed provider REGISTRY: the local/hosted backends register
    there and build_reranker keeps this prefix dispatch byte-identical (an unknown prefix still
    falls through to the hosted backend, which litellm validates — fail-open at call time)."""
    from stoa.providers.registry import build_reranker
    return build_reranker(model_id, settings)


# ---------------------------------------------------------------------------------------------------
# The reranker-BUILDER seam. An optional deployment layer can install a builder that, given the
# request/partition session, returns a TENANT-STAMPING reranker (a HostedReranker subclass overriding
# the attribution hooks) — so a hosted rerank's spend/usage is attributed to the brain's OWNER. Default
# None = build_reranker(model_id, settings) verbatim (session ignored) → byte-identical single-user.
# Mirrors the pipeline's _synthesis_llm_resolver / _write_tenant_resolver global-hook shape (one
# process-wide hook, not a ContextVar — a rerank spans the request/partition thread, and there is
# exactly one installed builder). ---------------------------------------------------------------------
_reranker_builder: "Callable[[str | None, Settings, Session | None], RerankerProvider | None] | None" = None


def set_reranker_builder(
        fn: "Callable[[str | None, Settings, Session | None], RerankerProvider | None] | None") -> None:
    """Install (or clear, with None) the reranker builder. An optional deployment layer installs a
    builder that returns a per-tenant tenant-stamping reranker (reading the tenant from the passed
    session's armed GUC); the default None keeps the engine's byte-identical build_reranker path."""
    global _reranker_builder
    _reranker_builder = fn


def build_reranker_for(model_id: str | None, settings: Settings,
                       session: "Session | None") -> RerankerProvider | None:
    """Resolve the reranker for a retrieval partition, threading the partition's OWN session through so
    an installed builder can read its armed tenant. No builder installed (OSS / self-host) → the
    `session` is IGNORED and this is EXACTLY `build_reranker(model_id, settings)` (byte-identical). An
    installed builder (managed) decides whether to wrap the resolved backend in a tenant-stamping
    subclass. Passing the session is additive: the partition already holds it in scope."""
    b = _reranker_builder
    if b is not None:
        return b(model_id, settings, session)
    from stoa.providers.registry import build_reranker
    return build_reranker(model_id, settings)
