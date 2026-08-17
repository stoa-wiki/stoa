export interface Brain {
  id: string;
  name: string;
  description: string;
  embed_model_id?: string;
  embed_dim?: number | null;
  // MCP per-brain write posture: when true, agents ingesting via MCP write
  // straight into the graph without the review gate. Owner-only; OFF by default.
  auto_write?: boolean;
  // Ownership at a glance: `shared` is true when this brain was granted to
  // you by someone else (then `shared_by` = the owner's {id, name}); false/absent
  // for a brain you own and in none-mode/solo. Additive — safe to omit.
  shared?: boolean;
  shared_by?: { id: string; name: string };
  // Per-brain maintenance (lint/prune) sharing posture. false (default) = OWNER-ONLY
  // maintenance; true = a write-collaborator may also run it (owner opt-in). Additive; defaults
  // false so single-user UX is byte-identical.
  curation_shared?: boolean;
  // Per-brain per-stage model-editing sharing posture. false (default) = OWNER-ONLY model
  // editing; true = a write-collaborator may also change per-stage models (owner opt-in). Additive;
  // defaults false so single-user UX is byte-identical.
  models_shared?: boolean;
}

// POST /brains/{id}/export result — the counts the engine wrote when it materialized the brain's
// portable bundle to disk (raw originals + markdown + wiki pages + the full knowledge export). Mirrors
// the backend `ExportOut` schema field-for-field. It is an ON-DISK bundle (same shape the CLI
// `stoa export` writes), NOT a browser download.
export interface ExportOut {
  nodes: number;
  edges: number;
  claims: number;
  sources: number;
  pages: number;
  events: number;
  entity_pages_written: number;
}

// The JSON-LD / RDF export document: the brain's knowledge graph serialized as JSON-LD
// (schema.org-typed `@graph`), returned by `POST /brains/{id}/export?format=jsonld`. The client
// treats it as an opaque JSON document it serializes to a downloadable `.jsonld` file, so an open
// record of key→value is enough here — the server owns the exact vocabulary/shape.
export type JsonLdDocument = Record<string, unknown>;

// One issue the on-demand health check (lint) found in a brain's graph. `kind` is a
// stable server enum — actionable kinds (duplicate_node → merge, contradiction → supersede,
// orphan_page → delete) each propose a graph change a human must approve; report-only kinds
// (stale_claim, dangling_link, empty_entity) are informational and can never be auto-applied.
// `empty_entity` = a name that was extracted but never accumulated any facts/edges (a hollow shell) —
// the normal, expected "worth knowing" state as a brain grows, never a defect. `target_id` is the
// affected node/claim/page/link uuid; `detail` is the human-readable explanation.
//
// Preview fields (additive; may be absent on an older backend, so treat as optional):
//   related_id     — the survivor node (merge) / older claim (supersede) uuid.
//   subject        — the clean, jargon-free thing this finding is about (dup name / newer claim
//                    text / page path). Rendered in the plain-English before→after.
//   related_label  — the other side of an actionable change (the survivor node name, or the older
//                    claim being superseded). Empty for report-only kinds.
export interface MaintenanceFinding {
  kind: string;
  target_id: string;
  detail: string;
  related_id?: string | null;
  subject?: string;
  related_label?: string;
}

// Cheap brain-composition counts for the Health tab's "worth knowing" read — computed on the lint the
// user already initiated so the header can say "117 entities · 200 facts · 43 pages" and frame the
// hollow-entity count against a positive denominator ("35 of 117 entities are still just names").
// `facts` counts ACTIVE claims (superseded history is kept but isn't a live fact). Additive +
// back-compat: only lint populates it; an old client ignores it. Mirrors the backend `BrainHealthStats`.
export interface BrainHealthStats {
  entities: number;   // Node rows in the brain
  facts: number;      // active claims
  pages: number;
  sources: number;
}

// The lint result: every finding the detectors surfaced (empty ⇒ the brain is tidy), plus the brain's
// composition `stats` (present for lint; absent on an older backend — treat as optional).
export interface MaintenanceLintResult {
  kind: "lint";
  findings: MaintenanceFinding[];
  stats?: BrainHealthStats | null;
}

// One per-finding apply result: what happened to a single finding on a prune + why.
// `reason` is the server's human-legible verdict: "applied" | "report-only" | "not approved" |
// "no change needed".
export interface MaintenancePruneOutcome {
  kind: string;
  target_id: string;
  applied: boolean;
  reason: string;
  subject?: string;
  related_label?: string;
}

// The prune result: how many approved findings were applied vs skipped, plus the (post-apply)
// findings list and the per-item outcomes. Report-only kinds are counted skipped even if
// "approved" — they never mutate.
export interface MaintenancePruneResult {
  kind: "prune";
  findings: MaintenanceFinding[];
  applied: number;
  skipped: number;
  outcomes?: MaintenancePruneOutcome[];
}

// One recent maintenance run ("recent activity"): a MaintenanceJob row. `applied_changes` holds
// the prune summary ({applied, skipped}) for a prune run, or {} for a lint.
export interface MaintenanceJobRow {
  id: string;
  kind: string;   // lint | prune
  mode: string;   // auto | interactive
  status: string;
  applied_changes: { applied?: number; skipped?: number } & Record<string, unknown>;
  created_at: string;
  // How many findings this run recorded (from the stored findings JSON) — lets the header show a plain
  // trend ("down from 28 last check"). Additive; may be absent on an older backend.
  findings_count?: number;
}

// The (kind, target_id) approval key a human opts into before a prune applies that finding.
export interface ApprovedFinding {
  kind: string;
  target_id: string;
}

// One knowledge-decision (curate) record in the Health tab's curation-activity feed — the who/when/
// why of a supersede / merge / delete. `actor` is {id,name} or null; a NULL actor renders as "you"
// (none-mode) or "unattributed" (a legacy row on an auth-on instance), never blank. `summary` is the
// server-built human sentence ("Merged duplicate … into …"). Owner/curation-gated, newest-first.
export interface CurateActivity {
  actor: AddedBy | null;
  summary: string;
  at: string;
}

// The Health tab's tamper-evident "History verified ✓" seal. `ok` true = the brain's per-brain
// SHA-256 hash-chain over its Event log recomputes intact — nothing in the sealed history was edited,
// deleted, or reordered since it was recorded. `ok` false = the chain broke; `broken_seq` names the
// first offending event and `reason` classifies it (entry_hash_mismatch = a field was edited;
// sequence_gap = an event was deleted; duplicate_seq / broken_link = reordered or inserted). A brand-new
// brain (total 0) is verified. `legacy_count` counts pre-seal rows — never a break. Owner/curation-gated.
export interface HistoryIntegrity {
  ok: boolean;
  verified_count: number;
  legacy_count: number;
  total: number;
  broken_seq: number | null;
  reason: string;
}

export interface IngestResult {
  source_id: string;
  committed: boolean;
  new_entities: number;
  updated_entities: number;
  new_claims: number;
  contradictions: number;
  pages_written: number;
  // Nodes the plan called new that were silently merged into a node a sibling/
  // concurrent writer created first (commit-time dedup). Optional for back-compat.
  merged_from_siblings?: number;
}

export type JobStatus = "pending" | "running" | "retrying" | "done" | "error";

// 202 response from the ingest/commit/reanalyze endpoints — poll the job for progress.
export interface IngestJobAccepted {
  job_id: string;
}

// 202 response from the batch ingest endpoint — one job id per uploaded file, in order.
export interface IngestBatchAccepted {
  job_ids: string[];
}

export interface IngestJob {
  job_id: string;
  kind: string; // analyze | commit | reanalyze
  status: JobStatus;
  stage: string; // canonical stage id (see api/stages.ts)
  step_i: number;
  step_n: number; // 0 = no sub-count for this stage
  detail: string;
  source_id: string | null;
  result: IngestResult | null; // populated when status === "done"
  error_detail: string | null; // populated when status === "error"
  is_retryable?: boolean; // true when the user can manually retry (status === "error")
  title?: string; // the source filename (from job_input.filename); empty for commit/reanalyze jobs
  review?: boolean; // analyze job dispatched in review mode — picks the right stage checklist
}

// A source analyzed but not yet saved (status='review'). Surfaced so the user can resume a
// review they navigated away from. (GET /brains/{brainId}/awaiting-review)
export interface AwaitingReview {
  source_id: string;
  title: string;
  created_at: string;
}

export interface Citation {
  n: number;
  source_title: string;
  brain_name?: string;   // display label (may collide — brain names aren't unique)
  brain_id?: string;     // stable unique key (brain UUID) for unambiguous attribution
  ref: string;
}

// A Source backing the answer, with a resolvable `stoa_url` deep-link the UI renders as a
// "view in stoa" hotlink. Server-built from trusted ids only; `stoa_url` is "" when unbuildable
// (the source still lists — never blocked on the link). `n` = the citation number(s) it backs.
export interface SourceProvenance {
  n: number[];
  source_id: string;
  source_title: string;
  brain_name?: string;
  brain_id?: string;
  stoa_url: string;
}

// One ordered stage of the retrieval trace ("how stoa found this"). `name` is the real stage
// id (vector | lexical | fuse | gate | rerank | graph_walk | assemble); `ran` = did it execute.
// `candidates`/`selected` are the optional funnel counts ("N candidates → M kept"); absent when
// the backend didn't record them for this stage.
export interface TraceStage {
  name: string;
  ran: boolean;
  detail?: string;
  candidates?: number | null;
  selected?: number | null;
}

// One retrieved seed chunk in the trace — the ACTUAL clean text stoa read + its source,
// brain-attributed for multi-brain queries. Visibility-scoped (only the caller's own retrieval).
// `score` is the relevance score the pipeline assigned this passage; absent when not carried.
export interface TraceChunk {
  source_title: string;
  text: string;
  brain_id?: string;
  brain_name?: string;
  score?: number | null;
}

// One knowledge-graph concept the walk traversed, brain-attributed.
export interface TraceConcept {
  name: string;
  type: string;
  brain_id?: string;
  brain_name?: string;
}

// The safe, caller-facing retrieval trace — ordered stages + the source
// ids the walk touched + the graph depth, PLUS the ACTUAL retrieved content (`chunks` + traversed
// `concepts`, each brain-attributed). Visibility-scoped. Present only when the request opted in.
export interface RetrievalTrace {
  stages: TraceStage[];
  seed_source_ids: string[];
  context_source_ids: string[];
  graph_depth: number;
  chunks?: TraceChunk[];
  concepts?: TraceConcept[];
  // The models that derived the answer (embed | rerank | chat); absent when not populated. A role
  // is present only when it ran (e.g. no "rerank" key when no reranker was configured).
  models?: Record<string, string> | null;
}

export interface Answer {
  text: string;
  citations: Citation[];
  embedder_note?: string;
  retrieval_note?: string;
  // Provenance layer (all optional — fail-open on the backend).
  sources?: SourceProvenance[];
  gap_note?: string;
  trace?: RetrievalTrace | null;
}

// --- Conversations --------------------------------------------------------
// A durable chat thread the caller owns in a brain. `title` is the (server-derived or user-set)
// label shown in the history sidebar; `updated_at` (ISO) drives the newest-first ordering. The
// list/create endpoints return this shape verbatim.
export interface Conversation {
  id: string;
  title: string;
  updated_at: string;
}

// One durable turn in a conversation transcript (oldest-first). `role` is who spoke; `text` is the
// message body; `created_at` (ISO) is when it landed. This is the SAVED transcript — a reopened
// thread renders these as prior turns above the live composer.
//
// `sources` (reopened-provenance): the ASSISTANT turn's deep-linkable sources — the SAME grain
// the live/streaming `done` payload carries — so a reopened thread renders clickable inline `[n]` +
// a Sources block, not inert markers. null/absent for USER turns AND legacy rows (pre-0029); those
// render as plain prose (byte-identical to before). Optional so every existing consumer is unaffected.
export interface ConversationMessage {
  role: "user" | "assistant";
  text: string;
  created_at: string;
  sources?: SourceProvenance[];
}

// GET /conversations/{id}/messages — the thread's metadata + its ordered transcript.
export interface ConversationTranscript {
  conversation: Conversation;
  messages: ConversationMessage[];
}

export interface AskStreamHandlers {
  onToken: (t: string) => void;
  onDone: (payload: {
    citations: Citation[];
    embedderNote?: string;
    retrievalNote?: string;
    sources?: SourceProvenance[];
    gapNote?: string;
    trace?: RetrievalTrace | null;
  }) => void;
  onError?: (message: string) => void;
  signal?: AbortSignal;
}

// Deep-link target — a source's metadata + its passages (chunks), so a `stoa_url` opens the
// exact source in-app. `passages` is the denoised text stoa extracted (ordinal-keyed for #passage-n).
export interface SourcePassage {
  ordinal: number;
  text: string;
}
export interface SourceDetail {
  id: string;
  brain_id: string;
  title: string;
  description?: string;
  content_type?: string;
  status?: string;
  passages: SourcePassage[];
}

// Concepts gallery: one extracted node + its two derived signals (degree, active-claim count).
export interface Concept {
  id: string;
  name: string;
  type: string;
  aliases: string[];
  summary: string;
  degree: number;
  claim_count: number;
}
export interface ConceptsPage {
  concepts: Concept[];
  total: number;
  types: string[];
}

// Interactive graph: viz-ready, adaptively-bounded nodes + edges.
export interface GraphNode {
  id: string;
  label: string;
  type: string;
}
export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  relation: string;
}
export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
  mode: string; // full | seeded | focus
  total_nodes: number;
  truncated: boolean;
  focus: string | null;
}

// Unified Library search + favorites.
export interface LibraryHit {
  type: string; // page | concept | source
  ref: string; // page path, or Node/Source uuid
  title: string;
  brain_id: string;
  subtitle?: string;
  favorite?: boolean;
}
export interface LibrarySearch {
  query: string;
  results: LibraryHit[];
}
export interface FavoriteItem {
  item_type: string;
  item_ref: string;
  brain_id: string;
  title?: string;
  subtitle?: string;
}
export interface FavoriteToggle {
  item_type: string;
  item_ref: string;
  brain_id: string;
  favorite: boolean;
}

export interface MergeCandidate {
  node_id: string;
  name: string;
  summary: string;
  confidence: number; // 0–100
}

export interface StagedEntity {
  name: string;
  type: string;
  summary: string;
  is_new: boolean;
  claims: string[];
  relationships: string[];
  candidates: MergeCandidate[];
  suggested: boolean; // top candidate is within auto-accept → pre-selected to merge
}

export interface StagedPlan {
  source_id: string;
  description: string;
  genre: string; // inferred document type (transcript|email|spec|...|other), surfaced read-only
  new_entities: number;
  updated_entities: number;
  total_claims: number;
  contradictions: number;
  merges_suggested: number; // new entities pre-selected to merge (within auto-accept)
  groups: Record<string, StagedEntity[]>;
}

export interface PageSummary {
  path: string;
  kind: string;
  title: string;
  updated_at: string;
}

export interface PageLink {
  target_path: string;
  resolved: boolean;
}

export interface PageBacklink {
  path: string;
  title: string;
}

export interface PageDetail {
  path: string;
  kind: string;
  title: string;
  body: string;
  updated_at: string;
  links: PageLink[];
  backlinks: PageBacklink[];
}

export interface LogEntry {
  ts: string;
  kind: string;
  summary: string;
}

// The self-host usage view (GET /usage), INSTANCE-LEVEL + TOKEN-based. The engine now
// records token usage into `usage_events` (default local sink), so `questions`/`documents` are exact
// counts this period and the `estimate_usd_*` band is a REAL token-based guiding estimate via the shared
// price map — the SAME data + map the managed account meter reads (no more count-derived rough guess).
// No `hedged` flag: the shared UsageMeter renders it in the solid-border "guiding estimate" framing,
// identical to managed.
export interface UsageView {
  questions: number;
  documents: number;
  period: string;
  estimate_usd_low: number;
  estimate_usd_high: number;
  estimate_label: string;
}

// Wiki-tab endpoints — TS mirrors of the backend Pydantic *Out schemas (snake_case, field-for-
// field). The Wiki rebuild consumes these; the contract is locked here.

// The uploader identity attached to a source / history event ({id, name}); null in none-mode/solo.
export interface AddedBy {
  id: string;
  name: string;
}

// One committed source in the Sources browser / tree / "Recently added" list.
export interface SourceSummary {
  id: string;
  title: string;
  category: string;
  content_type: string;
  added_at: string | null;
  concept_count: number;
  claim_count: number;
  snippet: string;
  added_by: AddedBy | null;
}

// The source reader body for the Denoised/Raw toggle. `text` is capped (→ `truncated`); a binary
// original (PDF/image) has empty `text` + an explanatory `note`.
export interface SourceContent {
  source_id: string;
  variant: string;
  format: string;
  text: string;
  truncated: boolean;
  is_binary: boolean;
  note: string | null;
}

// One active, cited fact on a concept's facts card.
export interface KeyClaim {
  id: string;
  text: string;
  source_id: string | null;
  source_title: string | null;
  passage: string | null;
  // Verbatim provenance:
  //  • source_quote — the exact substring the claim was drawn from (null when there's no located quote).
  //  • source_verified — the faithfulness verdict. True for verified + legacy claims; false ONLY when
  //    stoa couldn't locate the quote (surfaced as a calm "source not verified" note, never dropped).
  //  • passage_ordinal — the source chunk ordinal, for the #passage-{ordinal} deep-link; null when
  //    the claim has no located passage.
  source_quote: string | null;
  source_verified: boolean;
  passage_ordinal: number | null;
  // Bitemporal-lite valid-time. The claim's real-world validity interval,
  // exactly as the source stated it (never inferred). `valid_to` null = open/ongoing ("since …").
  // Both null for the undated majority + legacy/imported claims → the facts card renders no interval.
  // `valid_precision` (year|month|day|datetime) is display-formatting metadata, never shown as jargon.
  valid_from: string | null;
  valid_to: string | null;
  valid_precision: string | null;
}

// A labeled relationship to another concept — used for outgoing (`related`) + incoming (`backlinks`).
export interface RelatedNode {
  id: string;
  name: string;
  type: string;
  relation: string;
}

// A source a concept's facts were extracted from (the provenance list).
export interface BuiltFrom {
  source_id: string;
  title: string;
  content_type: string;
}

// Structured facts for a concept: cited claims, labeled relations/backlinks, built-from sources,
// and `page_path` (the wiki entity page carrying the prose).
export interface ConceptDetail {
  id: string;
  name: string;
  type: string;
  aliases: string[];
  summary: string;
  key_claims: KeyClaim[];
  related: RelatedNode[];
  backlinks: RelatedNode[];
  built_from: BuiltFrom[];
  page_path: string;
}

// One event on a concept's fact-history timeline. `kind` is "add" or "supersede". Newest-first.
// `superseded_by_text` (supersede events only) is the text of the claim that REPLACED the retired one
// — the timeline shows "… → replaced by X". Absent/null for adds + legacy supersedes (renders as before).
export interface HistoryEvent {
  kind: string;
  text: string;
  at: string | null;
  source_id: string | null;
  source_title: string | null;
  added_by: AddedBy | null;
  superseded_by_text?: string | null;
}
