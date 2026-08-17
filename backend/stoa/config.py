from typing import Literal

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict


class NavLink(BaseModel):
    """One operator-configured extra top-bar link — a plain label + href pair.

    Generic capability: the operator (or an automated control plane) names both the label and the
    destination; the engine hardcodes neither. Surfaced read-only to the SPA via /instance (like the
    hosting edition), so a first-party outer shell can add its own links to the top bar without the
    engine knowing anything about them."""

    label: str
    href: str


class Settings(BaseSettings):
    """Single source of truth for provider selection + credentials.

    Read from environment variables prefixed with STOA_ (e.g. STOA_S3_BUCKET).
    """

    model_config = SettingsConfigDict(env_prefix="STOA_", env_file=".env", extra="ignore")

    # Database
    database_url: str = "postgresql+psycopg://stoa:stoa@localhost:5432/stoa"

    # Storage provider. A plain str (NOT a Literal): the valid set is now the provider REGISTRY
    # (stoa/providers/registry.py), so an external layer can register another backend without editing
    # this enum. A bad value fails LOUDLY in build_storage naming it + listing what's registered.
    storage_provider: str = "filesystem"
    storage_fs_root: str = "./_stoa_storage"
    # Document converter (raw bytes -> markdown). Registry-keyed like the providers above;
    # only "markitdown" ships today (Docling/Textract slot in behind the same DocumentConverter
    # interface). A bad value fails loudly in build_converter. Kept a plain str for the same
    # extensibility reason as the provider fields.
    document_converter: str = "markitdown"
    s3_bucket: str = ""
    # No stoa-specific region default — resolve from AWS's own chain (AWS_REGION / ~/.aws/config)
    # so region isn't a stoa var a user must know. LiteLLMProvider passes aws_region_name
    # only when non-empty (llm.py:_params_for), so an empty value defers to boto3's resolution.
    aws_region: str = ""
    # Path to the built frontend (SPA) to serve from FastAPI. Unset in dev/test (the API
    # runs alone); set in the Docker image so one origin serves both UI and API.
    static_dir: str | None = None

    # Hosting edition. The honest "where your data lives" signal the UI's LocationBadge reads
    # per brain. EXPLICIT, never auto-detected — the badge tells the truth only because an operator
    # (or a hosting control plane) set it, not because code guessed from an env var. Three values:
    #   local        — on your machine (docker compose up on your own laptop/server, no auth).
    #   self-hosted  — you deployed stoa to your own cloud/server. Still YOUR data, not hosted for you.
    #   managed      — hosted for you by a managed service. Reserved strictly for that hosting control
    #                  plane; a brain in your own cloud reads "self-hosted", never "managed".
    # Default "self-hosted" (the honest fallback for a real deployment); the local docker path sets
    # STOA_HOSTING_EDITION=local, and a managed host sets "managed". Surfaced read-only to the SPA.
    hosting_edition: Literal["local", "self-hosted", "managed"] = "self-hosted"

    # Optional operator-configured extra top-bar navigation links (each a {label, href} pair). Parsed
    # from STOA_NAV_LINKS as a JSON list, e.g. '[{"label":"Docs","href":"https://…"}]'. EXPLICIT +
    # config-driven, exactly like hosting_edition above — the engine hardcodes no labels or hrefs, it
    # only surfaces read-only whatever the operator (or an automated outer shell) set. DEFAULT EMPTY,
    # so an unset deployment's top bar is byte-identical (nothing extra rendered). Surfaced read-only to
    # the SPA via /instance; deliberately NOT a DB-overridable settings-UI field — a boot/env control.
    nav_links: list[NavLink] = []

    # LLM provider. A plain str (NOT a Literal): the valid set is the provider REGISTRY
    # (stoa/providers/registry.py) so an external layer can register another backend without editing
    # this enum; the `fake` test provider + bedrock/openai/anthropic/ollama register there at import. A
    # bad value fails LOUDLY in build_llm naming it + listing what's registered.
    llm_provider: str = "fake"
    # Newer Anthropic models on Bedrock require a cross-region INFERENCE PROFILE id
    # (the `us.` prefix), not the bare on-demand model id — otherwise Converse raises a
    # ValidationException. Override per-region as needed (e.g. `eu.`/`apac.`).
    bedrock_model_id: str = "us.anthropic.claude-opus-4-8"
    bedrock_embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    # Bedrock dual-auth: leave empty to use the deploy environment's AWS credential chain
    # (AWS_PROFILE / env keys / the Fargate task role — the default). Set a Bedrock API key
    # (bearer token) to authenticate with that instead; litellm reads it per call.
    bedrock_api_key: str = ""
    # BYO-key credentials (server-side). Empty = provider not configured.
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    google_api_key: str = ""
    # Ollama (OpenAI-compatible) base URL the OPERATOR configured. Empty = Ollama not configured
    # (so it isn't shown as a set-up provider and its models aren't offered). The real provider-call
    # path falls back to http://localhost:11434 at the call site (providers/llm.py) so genuine
    # local-dev Ollama still works with nothing set. Set this (env or Settings) to point stoa at any
    # reachable Ollama — a remote GPU box, a tunnel, host.docker.internal inside Docker, etc.
    ollama_base_url: str = ""
    # Optional per-task model overrides (litellm provider/model strings). None = use the
    # selected provider's default for that task. (A later iteration moves these into the DB Settings panel.)
    model_embed: str | None = None
    model_describe: str | None = None
    model_extract: str | None = None
    model_reconcile: str | None = None
    model_chat: str | None = None
    # Optional instance-default reranker model (litellm provider/model string, or "local/<name>"
    # for the bundled FlashRank backend). None/empty = no reranker (off). New brains snapshot this
    # at creation; it's a cross-encoder, NOT a Task — see providers/reranker.py.
    model_reranker: str | None = None
    # Force the structured-output request SHAPE for EXTRACT/DESCRIBE — "json_schema" (strict
    # response_format) or "function" (legacy forced tool-call). None (default) = let the per-model
    # gate (providers/capabilities.structured_output_mode) decide, which is the right behavior for
    # every real deploy. Exists ONLY as the A/B evaluation lever (compare the two shapes on the same
    # model, everything else held fixed) + an operator escape hatch if litellm's metadata is ever
    # wrong for an id. Invisible plumbing — NOT surfaced in the Settings UI.
    model_structured_mode: str | None = None
    # Fail-closed egress-lock (default-off): a comma-separated allowlist of litellm provider prefixes
    # (e.g. "bedrock/,local/") this deployment is allowed to send inference to. Empty (default) = the
    # feature is OFF → byte-identical behavior. When set, an off-boundary model string is refused BEFORE
    # dispatch at BOTH the per-brain models write-path (422) AND at the litellm dispatch boundary
    # (LiteLLMProvider + HostedReranker), so a confidential deployment can't be pointed off-boundary by a
    # per-brain override, an env/instance model string, or a pre-existing stored value (providers/
    # egress_lock.py). A DEPLOYMENT/env control ONLY — deliberately NOT a DB-overridable managed field
    # (settings_store._ALL_FIELDS), so the boundary can't be relaxed through the settings UI. Generic:
    # no AWS-isms; the operator names whatever prefixes their boundary permits.
    model_allowed_prefixes: str = ""

    # Interactive graph viz. The ADAPTIVE node cap for the /brains/{id}/graph endpoint: a
    # brain with <= this many nodes renders its FULL graph (the satisfying whole-brain
    # constellation React Flow + dagre lay out instantly); a larger brain returns a "seeded" core
    # of the top-N-by-degree nodes with expand-on-click (focus/depth). 300 sits above the size of a
    # typical personal KB (so almost every brain gets the full graph) yet below where React
    # Flow/dagre layout starts to lag in the browser — the perf/UX sweet spot, no user knob. Not
    # retrieval-touching (a viz bound only), so tuning it does NOT force an eval rebuild.
    graph_viz_max_nodes: int = 300
    # Hard cap on edges returned by the graph endpoint (client-payload guard for a dense small
    # brain whose node count fits but whose edge count is large). Above the node cap this rarely
    # bites (the seeded core is small); it's the belt-and-suspenders bound on payload size.
    graph_viz_max_edges: int = 2000

    # Retrieval tuning
    # How many edge-hops to walk out from the vector seed nodes during graph expansion.
    # Default 1 (single hop) preserves current behavior; raise it to surface facts that are
    # connected but several hops away (the cross-document synthesis stoa is built for).
    retrieval_graph_depth: int = 1
    # Number of nearest chunks used as vector entry points before graph expansion.
    retrieval_seed_k: int = 8
    # Hybrid retrieval (semantic + keyword). Always-on by default and invisible — it is
    # strictly-better recall via rank fusion, so there is no user-facing toggle; this flag exists
    # for the eval A/B and as an emergency operator off-switch. candidate_k is the WIDE per-signal
    # pool retrieved before fusion (room for RRF to reorder + the Phase-3 reranker to work on);
    # seed_k stays the final count that gates the graph walk.
    retrieval_hybrid: bool = True
    retrieval_candidate_k: int = 50

    # Vector node-seeding: how the graph walk's ENTRY nodes are chosen from the seed chunks.
    # Historically seeding was substring-only — a node was seeded only if its stored name literally
    # appeared in the seed-chunk text, so an entity referenced by a SYNONYM/paraphrase (not its exact
    # name) was silently missed and its whole subgraph lost from retrieval. When ON, each seed chunk's
    # embedding also pulls in the cosine-nearest nodes within the brain (reusing the shared
    # node_vector_candidates query), UNIONed with the substring hits — so synonym-referenced entities
    # are seeded too. Additive (belt-and-suspenders): exact-name substring hits are never dropped, so
    # this can only add recall, never regress it. Brain-scoped (never seeds cross-brain); nodes without
    # an embedding are skipped. Always-on by default (invisible, strictly-better recall); the flag is
    # the eval A/B + operator off-switch (OFF restores the exact substring-only behavior).
    retrieval_seed_vector: bool = True
    # Cosine-distance ceiling (pgvector cosine distance in [0, 2]; smaller = more similar) for a node
    # to be vector-seeded from a seed chunk. Starts from resolution_suggest_distance (0.25) — the
    # "plausible same concept" band, deliberately more generous than the strict auto-accept bar, since
    # seeding is recall-oriented (catch the synonym) and the PPR walk + specificity down-weighting
    # tolerate a few extra entry nodes. Eval-tunable (retrieval-touching). This is the DEFAULT/fallback:
    # cosine geometry is per-embedder, so a brain's per-embedder calibration overrides it per-brain when
    # present (calibrated_thresholds.seed_max_distance — see stoa.calibration.resolve_brain_thresholds).
    # 0.25 is correct for the default Titan embedder; on a "hot" embedder (bge-small) the calibrated
    # ceiling is looser (~0.50), which is what makes synonym node-seeding fire there instead of
    # silently degrading to substring-only. A NULL-calibration brain uses this value → byte-identical.
    retrieval_seed_max_distance: float = 0.25
    # Top-k cosine-nearest nodes considered per seed-chunk embedding (per brain). Mirrors
    # resolution_candidate_k (5) — a small fan-out that keeps seeding cheap while catching the
    # synonym-referenced entity.
    retrieval_seed_vector_k: int = 5

    # State-of-the-art graph traversal: Personalized PageRank over the existing nodes/edges,
    # replacing the uniform fixed-hop flood. Retrieval-time (reuses the frozen brain; A/Bs against
    # eval/baseline.json). DEFAULT OFF until the corpus_multihop A/B clears the pre-committed bar
    # — then this flips per the measured result (like the content-aware default). The
    # flag + machinery stay either way (eval A/B dimension + operator escape hatch). When ON, a
    # bridge document the walk discovers has its best chunk PROMOTED into the cited seed list
    # (additive — never demotes existing seeds, so it cannot reproduce the reranker's exact-term
    # regression). Three-layer fallback (full-map -> bounded subgraph -> today's fixed-hop walk)
    # means the user is never worse off than today.
    # The default flips ON: PPR is free (pure numpy), additive-safe (it can only
    # ADD a bridge chunk, never demote), and now fired ADAPTIVELY by the retrieval gate (only on
    # low-confidence queries; skipped when cheap retrieval already nailed the answer). Monotonic-safe:
    # PPR-behind-the-gate is strictly >= today's fixed-hop default on every query. So it joins
    # the default path with no reranker dependency — the free, universal every-install win.
    retrieval_ppr: bool = True
    # PPR damping: probability the walk follows an edge; 1-damping restarts at the query seeds.
    # 0.5 is HippoRAG's tuned value (deliberately NOT web-PageRank's 0.85 — high restart keeps the
    # diffusion anchored near the query, an associative recall, not a global authority score).
    ppr_damping: float = 0.5
    # Max bridge chunks promoted into the cited seed list per query (additive, bounded).
    ppr_promote_k: int = 3
    # Subgraph size guard: at/below this node count PPR runs over the FULL brain graph (layer 1);
    # above it, fall back to a bounded ego-subgraph around the seeds (layer 2 — scale-safe; lines
    # up with the GraphStore seam). Personal KBs sit far below this; ms in numpy at this scale.
    ppr_max_nodes: int = 4000

    # Adaptive retrieval gate: a cheap, always-on, no-LLM per-query decision about which
    # expensive/risky mechanisms fire — suppress the reranker on exact-term lookups (its measured
    # harm), fire PPR only when cheap retrieval looks low-confidence. Always-on (UX-first: invisible,
    # automatic); the flag exists for the eval A/B + an operator escape hatch. When False, the gate
    # returns an all-permit decision → behavior is identical to the gate being absent.
    retrieval_gate: bool = True
    # How many top per-arm hits the cross-arm agreement signal compares (rank-based, calibration-free).
    gate_agreement_topk: int = 3
    # Agreement overlap (count of shared top-k (kind,ref_id) across arms) at/above which retrieval is
    # deemed "confident" → skip the reranker AND skip PPR. Tuned on corpus_multihop/: high
    # enough that the 10 genuine multi-hop queries read low-agreement (escalate), low enough that
    # saturated single-hop lookups read confident (skip). Default 2 = "both arms' top-3 share >=2".
    gate_agreement_min: int = 2

    # Chunking + context sizing. Sized in TOKENS via stoa/tokens.py (litellm, offline).
    # Invisible by default — cheap, safe, strictly-better mechanics, so no user-facing toggle;
    # these exist for the eval A/B + operator tuning (like retrieval_candidate_k). chunk_* are
    # INGESTION-touching (a change re-chunks/re-embeds → forces an eval rebuild); the budget is
    # retrieval-time. Defaults are the researched SOTA (~512-tok chunks, ~12% overlap, a modest
    # conservatively-filled budget).
    chunk_target_tokens: int = 512
    chunk_overlap_tokens: int = 64
    context_budget_tokens: int = 8000

    # Contextual Retrieval: the per-chunk LLM situating blurb (layer 3). Always-on by
    # default; adaptively skipped for ≤1-chunk docs (situate_chunks) and disableable here for
    # cost-sensitive / weak-local-model deployments. The cheap deterministic context layers (doc
    # title, section breadcrumb, doc description) are unconditionally always-on regardless.
    contextual_retrieval: bool = True

    # Content-aware ingestion: infer document genre at DESCRIBE and feed it + the per-file
    # description into extraction as soft guidance. Cheap (piggybacks the DESCRIBE call) and fail-open.
    # DEFAULT OFF: the real-Bedrock A/B on the realistic multi-chunk corpus measured it a statistical
    # NULL — content-aware ON vs OFF gave McNemar p=1.0, no measurable genre-slice lift, and a hair-worse
    # recall (all_recall 0.846 vs 0.885). Per the pre-committed eval decision rule we don't keep it on
    # without evidence. The flag + machinery stay, so it's a one-line re-enable if a better instrument
    # (this eval is recall-led; content-aware is an extraction-quality feature) later measures a lift. Still
    # INGESTION-touching (changes the extracted graph → forces an eval rebuild) when toggled on.
    content_aware_extraction: bool = False

    # Ingest soft-prior toggle. The ingest soft-prior (extract.py::_type_shortlist_block)
    # injects the brain's already-known entity-type labels into the next EXTRACT prompt as REUSE
    # pressure (never a hard enum — a novel type is still captured). It is UX-invisible + always-on by
    # default (a legacy/empty-vocab brain gets a byte-identical no-prior prompt anyway). This flag exists
    # ONLY so the exit-gate "no recall harm" A/B can ISOLATE the prior's effect on corpus_multihop (prior-on vs
    # prior-off), which was otherwise unmeasurable because the prior ran unconditionally. When False the
    # pipeline passes an EMPTY shortlist to extract() → the prompt is byte-identical to the no-prior prompt.
    # INGESTION-touching (flipping it changes the extracted graph → forces an eval rebuild when toggled) —
    # registered in eval/arms.py::_INGESTION_TOUCHING + eval/fingerprint.py.
    extraction_type_prior: bool = True

    # Verbatim source-span per claim + the deterministic faithfulness gate.
    # When ON (default) the extractor emits the exact quote supporting each claim, and at commit that
    # quote is located in its source chunk (exact → fuzzy → flag) to stamp the claim's span +
    # source_verified (the hallucination detector). Cheap (one extra field in the same forced-
    # structured EXTRACT call; the locate is pure/deterministic). INGESTION-touching (changes the
    # stored claim provenance → forces an eval rebuild when toggled) — registered in
    # eval/arms.py::_INGESTION_TOUCHING. OFF makes the EXTRACT prompt/schema byte-identical to the no-span baseline
    # and skips the gate (the eval off-arm + operator escape hatch).
    extraction_span: bool = True

    # Bitemporal-lite (valid-time). When ON (default) the extractor emits the
    # real-world validity (valid_from/valid_to/valid_precision) of each claim — EXPLICIT-ONLY, never
    # inferred — and the reconcile CONTRADICTS consequence uses it to COEXIST two facts that were true at
    # DIFFERENT times instead of wrongly superseding one. Cheap (three extra nullable fields in the same
    # forced-structured EXTRACT call; the interval logic is pure/deterministic). INGESTION-touching
    # (changes the stored claim validity → forces an eval rebuild when toggled) — registered in
    # eval/arms.py::_INGESTION_TOUCHING + eval/fingerprint.py. OFF makes the EXTRACT prompt/schema
    # byte-identical to the no-valid-time baseline and the reconcile branch degrades to today's supersede (the eval off-arm +
    # operator escape hatch).
    extraction_valid_time: bool = True

    # Entity-resolution tuning (review-mode vector-similarity merge suggestions).
    # Distances are pgvector cosine distance in [0, 2]; smaller = more similar.
    # How many nearest existing nodes to consider as merge candidates for an extracted entity.
    resolution_candidate_k: int = 5
    # Show an existing node as a merge candidate in review when its distance is at/below this.
    resolution_suggest_distance: float = 0.25
    # Pre-select a candidate as "will merge" (still reversible before commit) at/below this.
    # Stricter than suggest_distance so only high-confidence matches arrive pre-checked.
    resolution_autoaccept_distance: float = 0.10
    # Maintenance lint: the cosine-distance ceiling for the vector near-duplicate detector
    # (_vector_duplicate_nodes) — it flags two DIFFERENT-named nodes as a possible merge when
    # they sit at/below this distance, catching "Bob"/"Robert" dups the lowercased-exact-name
    # check misses. This is a human-reviewed PROPOSAL, never an auto-merge, so it's tuned to the
    # STRICT end: 0.10 matches ingest's high-confidence auto-accept bar (resolution_autoaccept_
    # distance), well inside the 0.25 "show as candidate" band — only very-near dups surface, so
    # false positives on a review board stay rare.
    maintenance_vector_dup_max_distance: float = 0.10
    # Maintenance lint: age ceiling (days) for the stale/aged-claim detector (_stale_claims).
    # An ACTIVE claim whose created_at is older than this is flagged for human review as
    # "aged without refresh" — report-only (ACTION_BY_KIND["stale_claim"] == "none"), never an
    # auto-delete. Default 365d (one year): long enough that routine, still-valid facts don't
    # spam a review board, short enough that genuinely stale knowledge surfaces within a year.
    # (Superseded-but-retained claims are flagged by the same detector independent of age.)
    maintenance_stale_claim_max_age_days: int = 365
    # Maintenance lint: the recurrence floor for the vocabulary-consolidation detector
    # (_duplicate_types). A pending TypeMergeSuggestion is surfaced as an OPTIONAL merge proposal on
    # the Health tab ONLY when its proposed (source) type has recurred — usage_count >= this floor —
    # so a one-off never floods the review queue (anti-flooding). Default 2: seen at
    # least twice. This is a review PROPOSAL, never an auto-merge (the whole surface is ignorable).
    maintenance_type_merge_recurrence_floor: int = 2

    # Canonicalization: the cosine-SIMILARITY floor (0..1; larger = more similar) at/above which
    # a novel type label's NEAREST stable (seed/approved) type is queued as an optional merge SUGGESTION
    # for human review (vocab.canonicalize_*). NEVER an auto-merge — the only auto-merge is the
    # deterministic normalization-twin fold. RECALIBRATED for the DEFAULT OSS embedder
    # (Bedrock Titan v2) from a real-Titan evaluation run (2026-08-13): genuine seed synonyms embed
    # LOW — company→Organization 0.253, individual→Person 0.461, the whole synonym band 0.135–0.461 —
    # FAR below the old 0.80 band, so the "tidy" suggestions never fired (recall 0.0) even though the
    # NEAREST seed was correct 11/12 times. Genuinely-novel labels sit at their nearest seed only
    # 0.061–0.253 (median ~0.13). 0.18 separates them: it suggests ~11/12 true synonyms (recall ≥0.80)
    # while leaving genuinely-novel concepts as accepted `proposed` types (no flood); the recurrence floor
    # above is the SECOND line of defense (a one-off suggestion never reaches the review queue). Suggestions
    # only ever target seed/approved anchors, so two distinct co-hyponym proposed types are never
    # co-suggested. EMBEDDER-DEPENDENT (cosine scale is per-embedder — recalibrate per embedder; the
    # merge-suggestion-recall evaluation cell validates it on the real default).
    vocab_merge_suggest_min_similarity: float = 0.18

    # Contradiction pre-filter (efficiency). reconcile() checks each NEW claim for a contradiction
    # against every ACTIVE claim already on the resolved node by asking the LLM (_CONTRADICTION_PROMPT)
    # — O(N*M) generation calls (N new claims x M existing claims on that node). When ON, a cheap
    # embedding pre-filter runs FIRST: the new claim's text and each existing claim's text are embedded
    # (an embed, NOT a generation — and existing-claim vectors are cached within the reconcile call), and
    # the expensive LLM contradiction check is SKIPPED for any existing claim whose claim-text cosine
    # distance from the new claim exceeds reconcile_contradiction_max_distance — i.e. a claim about a
    # clearly DIFFERENT aspect of the same entity never reaches the LLM. Correctness-first, tuned
    # HIGH-RECALL: a genuine contradiction restates the SAME fact with an opposing value, so it embeds
    # far closer than the (generous) ceiling and is still LLM-checked; the pre-filter only drops the
    # obviously-off-topic pairs and must NEVER silently drop a real contradiction — so any doubt fails
    # SAFE (empty/degenerate/None embeddings keep the pair for the LLM). Claims carry no stored embedding
    # (unlike Node/Chunk/Page), so the text is embedded on the fly through the brain's pinned embedder
    # (BrainEmbedder) — no schema change, no migration, no backfill. OFF restores today's exhaustive
    # check (every same-node pair LLM-checked) for validation / an A/B parity run + as an operator
    # escape hatch. NOTE: the win scales with how many claims a node has accumulated (a hot entity with a
    # long history) — for a node with only a handful of claims the O(N*M) is already tiny and the added
    # embed cost roughly offsets the saved generations; the filter's safety depends on the embedder
    # being SEMANTIC (a non-semantic embedder would place unrelated texts at ~equal distance).
    # DEFAULT OFF (correctness-first, honoring the never-drop-a-genuine-contradiction guardrail): the
    # exhaustive check is the shipped default so no real contradiction can be missed — including the
    # logically-contradictory-but-semantically-distant case ("deadline is March" vs "project cancelled")
    # that a fixed cosine ceiling can't guarantee to catch. Flip ON only after an A/B evaluation validates
    # the 0.6 ceiling on real claim embeddings; the win is marginal (candidate set is already one node's
    # claims) so exhaustive-by-default costs little.
    reconcile_contradiction_prefilter: bool = False
    # Cosine-distance ceiling (pgvector cosine distance in [0, 2]; smaller = more similar) above which an
    # existing same-node claim is deemed clearly unrelated to the new claim and skips the LLM
    # contradiction check. Deliberately GENEROUS / recall-oriented: a real contradiction must sit at or
    # below it. RECALIBRATED for the DEFAULT OSS embedder (Bedrock Titan v2) from a real-Titan evaluation
    # run (2026-08-13): a genuine value-substitution contradiction ("The CEO is Dana Reyes." vs
    # "…Morgan Vale.") sits at cosine distance 0.754 — the differing VALUE dominates a short factual
    # claim, so a same-attribute contradiction embeds FARTHER apart than one might expect (the old 0.6
    # ceiling would have DROPPED it). Measured genuine-contradiction band tops out at ~0.75; the
    # clearly-unrelated tail clusters >0.80 (the bands overlap — there is no clean gap, which is WHY this
    # stays a marginal, default-OFF efficiency knob). 0.80 keeps every observed same-attribute
    # contradiction (with ~0.05 headroom) while still filtering the orthogonal tail. EMBEDDER-DEPENDENT
    # (a different embedder rescales cosine — recalibrate this per embedder; the parity-check evaluation
    # cell validates it on the real default). A far-rephrased contradiction beyond the ceiling is the
    # documented far-rephrase caveat and the reason the feature ships OFF (the exhaustive check is fail-safe).
    reconcile_contradiction_max_distance: float = 0.80

    # Ingestion resilience (graceful failure + retry). Values match the AWS SDK 2026
    # "standard" retry profile: full-jitter exponential backoff, base 1s, cap 20s, 3 attempts.
    ingest_max_attempts: int = 3                  # 1 initial attempt + 2 retries
    ingest_retry_backoff_base: float = 1.0        # seconds
    ingest_retry_backoff_cap: float = 20.0        # seconds
    ingest_job_heartbeat_interval: float = 30.0   # how often a running worker pings
    ingest_job_stale_after: float = 120.0         # heartbeat older than this ⇒ orphaned
    ingest_recovery_sweep_interval: float = 60.0  # periodic orphan-sweep cadence

    # Auto-description (DESCRIBE stage): bounded prefix of the converted markdown fed to the
    # one-line summarizer, to cap token cost (the goal is a one-liner, not a full summary).
    ingest_describe_max_chars: int = 4000

    # Extraction structured-output repair: how many times to re-ask the LLM for valid JSON after a
    # parse/validation slip, before giving up (Layer-2 safety net behind tool-calling; 0 disables).
    extract_repair_attempts: int = 2

    # --- Auth. All default to the zero-friction no-auth path. ---
    # none = no login (every request is the implicit owner); proxy = trust a gateway header behind a
    # provenance guard; oidc = delegate login to an OIDC provider. stoa NEVER stores a credential.
    auth_mode: Literal["none", "proxy", "oidc"] = "none"
    # proxy mode: the identity header to read (REQUIRED in proxy mode, no default) + a MANDATORY
    # provenance guard (at least one of the three below), else the app refuses to boot.
    auth_proxy_header: str = ""                 # e.g. "X-Auth-Request-Email" / "Remote-Email"
    auth_trusted_proxy_ips: str = ""            # comma-sep IPs/CIDRs; the peer must match
    auth_shared_secret: str = ""                # a secret header value the proxy injects
    auth_shared_secret_header: str = "X-Stoa-Proxy-Secret"  # header the proxy injects the shared secret into
    auth_allow_untrusted_proxy: bool = False    # explicit override to accept peer '*' (documented risk)
    # proxy-JWT guard (strongest; e.g. Cloudflare Access) — verify a signed assertion.
    auth_jwt_jwks_url: str = ""
    auth_jwt_audience: str = ""
    auth_jwt_issuer: str = ""
    auth_jwt_header: str = "Cf-Access-Jwt-Assertion"
    # Owner bootstrap. Comma-separated VERIFIED emails an operator DESIGNATES as
    # allowed to claim the instance owner/admin role — the industry-standard "operator names the
    # owner out-of-band" pattern (GitLab root-at-install, Discourse admin-email, Sentry createuser),
    # NOT "whoever hits the URL first". Owner-claim ALSO requires a verified email regardless of this
    # list. Empty (default) = zero-config: the first VERIFIED login becomes owner. An OPEN-SIGNUP
    # deployment (anyone can log in) MUST set this, or a random early visitor could seize admin. A
    # login that isn't eligible is created as a normal user; the instance simply has no owner until an
    # eligible identity logs in (fail-closed). Matches auth_oidc_providers' comma-sep string style.
    auth_owner_emails: str = ""
    # oidc mode.
    auth_oidc_issuer: str = ""
    auth_oidc_client_id: str = ""
    auth_oidc_client_secret: str = ""
    auth_oidc_redirect_url: str = ""
    auth_oidc_logout_url: str = ""   # IdP logout endpoint for RP-initiated logout when the IdP omits
                                     # end_session_endpoint (Cognito). Empty → local-only logout. CDK sets it.
    # The browser-facing origin (scheme://host[:port]) of this instance when it runs behind a
    # reverse proxy / CDN that terminates TLS and rewrites Host (e.g. CloudFront). Used by the CSRF
    # Origin check, which otherwise sees the internal proxy->app origin (request.base_url =
    # http://<internal-alb-dns>/) and would reject legitimate same-site cookie writes as "bad origin".
    # This is CONFIG, never derived from X-Forwarded-*/Forwarded headers — trusting those to decide
    # the CSRF authority is a well-known bypass footgun (a spoofed header would defeat the check).
    # Leave empty for direct/local serving (then the request's own base_url is authoritative). If
    # empty but auth_oidc_redirect_url is set, the public origin is derived from it (it already
    # encodes the public scheme://host), so the check can't drift from what the deploy configured.
    auth_public_origin: str = ""
    # MCP transport (DNS-rebinding) Host/Origin allowlist for the mounted /mcp endpoint. The SDK
    # defaults to localhost-only, which 421s behind a proxy/CDN (CloudFront->ALB forwards a non-
    # localhost Host). Comma-separated Host patterns (SDK syntax: exact, or "base:*" port-wildcard).
    # Empty (default) = the local dev path keeps the SDK's safe localhost-only default. In the
    # deployed/proxied edition set this (the CDK will) to the public host + the ALB host. A bare "*"
    # ANYWHERE in the list = allow any Host (disables the check; wildcard-wins semantics — so
    # "*,extra" still allows all, not a literal "*"+extra allowlist that would 421 everything).
    # Acceptable ONLY because CloudFront X-Origin-Verify + the ALB SG + PAT auth already gate the
    # endpoint; the Host check is redundant there.
    mcp_allowed_hosts: str = ""   # e.g. "d123.cloudfront.net,d123.cloudfront.net:*,*.elb.amazonaws.com:*"
    # Cross-origin allowlist for this engine's /api (config-driven, GENERIC, off by default). A comma-
    # separated list of EXACT browser origins (scheme://host[:port]) permitted to call /api cross-origin
    # WITH credentials. Empty (default) = today's behavior byte-identical: same-origin only when auth is
    # on, "*" (no credentials) in none-mode. Set this when a trusted first-party web app runs on a
    # different origin than the engine and must reach it from the browser (e.g. a hosted control-UI
    # reaching a stoa engine on the user's own machine — the "list/link, never serve/read" pattern). Each
    # entry is matched EXACTLY (never a wildcard subdomain); a literal "*" is NOT honored here (use
    # none-mode for open CORS) so this can only ever ADD explicit, credentialed origins.
    cors_allowed_origins: str = ""
    # Extra origins appended to the auth-mode CSP's `connect-src` directive (config-driven, GENERIC, off by
    # default). A space- or comma-separated list of origins added to `connect-src` ONLY — never
    # script-src/default-src/object-src or any other directive (the XSS-relevant ones stay locked). Empty
    # (default) = the CSP is BYTE-IDENTICAL to today, so the public OSS app is unchanged. Set this when a
    # first-party web app served by this engine must fetch a DIFFERENT origin from the browser (e.g. a
    # hosted control-UI that probes a co-located engine — the "list/link, never serve/read" pattern). The
    # origins come from config, never a literal in code, so this stays location-agnostic + public-clean; it
    # can only ever ADD explicit connect targets, and even then a script can reach only 'self' + these.
    csp_connect_src_extra: str = ""
    # Max size (MB) for a file the LOCAL (stdio) stoa_ingest_document will read off disk. A generous
    # default; oversized files raise a clean MCPToolError instead of OOMing the process.
    mcp_max_file_mb: int = 25

    # --- OAuth 2.1 authorization server. Opt-in, OFF by default. ---
    # When True AND auth_mode != none AND served over HTTPS, stoa runs its own OAuth AS (HTTPS enforced at boot, not here)
    # (DCR + consent + token issuance) so MCP clients (ChatGPT/Claude.ai/…) can self-onboard.
    oauth_as_enabled: bool = False
    # DCR (RFC 7591) open registration. True = any client may POST /register (rate-limited).
    # False = registration disabled (only pre-registered static clients). Open is the default
    # because it's what every popular client uses to connect.
    oauth_dcr_open: bool = True
    # Access-token lifetime (seconds); refresh tokens rotate. Short-lived per OAuth 2.1.
    oauth_access_token_ttl: int = 3600
    # Authorization-code lifetime (seconds) — RFC 6749 recommends <= 600.
    oauth_code_ttl: int = 300
    # Comma-separated OIDC provider slugs for multi-provider login (e.g. "google,okta"). Must be
    # OIDC-compliant providers (discovery doc + email_verified claim); "github" is rejected at
    # registration (not OIDC — a dedicated adapter is a follow-up).
    # Empty = the single legacy stoa_idp provider (backward-compatible).
    auth_oidc_providers: str = ""

    # Rate-limiting the auth/OAuth endpoints. Per-IP token buckets. Generous defaults — these
    # protect against brute-force/DoS/DCR-abuse without hindering real use. capacity = burst size,
    # refill_per_min = sustained rate. The open-DCR /register surface is capped hardest (pre-auth).
    ratelimit_enabled: bool = True
    ratelimit_register_capacity: int = 20
    ratelimit_register_refill_per_min: float = 20.0
    ratelimit_token_capacity: int = 120
    ratelimit_token_refill_per_min: float = 120.0
    ratelimit_authorize_capacity: int = 60
    ratelimit_authorize_refill_per_min: float = 60.0
    ratelimit_login_capacity: int = 30
    ratelimit_login_refill_per_min: float = 30.0
    ratelimit_retry_after_seconds: int = 60

    # Server-side session cookie for the OIDC-authenticated SPA.
    auth_session_secret: str = ""               # required when auth_mode != none (signs session ids)
    auth_session_idle_seconds: int = 60 * 60 * 8
    auth_session_absolute_seconds: int = 60 * 60 * 24 * 7

    # C3 group-sharing: how long a caller's login-time IdP/OIDC group snapshot (identities.groups,
    # stamped at each login) is trusted for authorization before it's treated as EMPTY (the freshness
    # gate — we can't re-query the IdP per request). None (default) = "as fresh as your login validity"
    # → falls back to auth_session_absolute_seconds at read time (effective_groups_max_age); an
    # enterprise sets an explicit value to tune it DOWN (e.g. 3600 = re-login within the hour to keep a
    # group-derived grant). Kept int|None (not a bare int) so "unset" can track the session lifetime
    # rather than freezing a literal that drifts when the operator retunes the session.
    auth_groups_max_age_seconds: int | None = None


def get_settings() -> Settings:
    return Settings()
