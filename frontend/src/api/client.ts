import type {
  Answer, ApprovedFinding, AskStreamHandlers, AwaitingReview, Brain, Citation, ConceptDetail,
  ConceptsPage, Conversation, ConversationTranscript, CurateActivity, ExportOut, FavoriteItem,
  FavoriteToggle, GraphData, HistoryEvent, HistoryIntegrity, IngestBatchAccepted, IngestJob, IngestJobAccepted, JsonLdDocument,
  LibrarySearch, LogEntry, MaintenanceJobRow, MaintenanceLintResult, MaintenancePruneResult,
  PageDetail, PageSummary, SourceContent, SourceDetail, SourceProvenance, SourceSummary, StagedPlan,
  UsageView,
} from "./types";

const BASE = "/api";

// --- CSRF ---------------------------------------------------------------------------
// Cookie-authed writes are guarded server-side by an Origin check + a synchronizer token. The SPA
// echoes that token in X-CSRF-Token on every state-changing request. The token is fetched lazily
// from GET /api/auth/csrf and cached; on a CSRF 403 we drop the cache and retry once (the session
// may have rotated). In none-mode the endpoint returns an empty token and the backend no-ops CSRF,
// so this is harmless there — we simply send nothing. The bearer/PAT path (CLI/MCP) never runs
// through the browser, so it's unaffected.
let _csrfToken: string | null = null;

// Test-only: clear the cached token so each test starts from a known state (the cache is a
// module-level singleton, so without this the fetch-order of the first write leaks across tests).
export function __resetCsrfCacheForTests(): void { _csrfToken = null; }

const isWrite = (method?: string) => !!method && !["GET", "HEAD"].includes(method.toUpperCase());

async function csrfToken(): Promise<string> {
  if (_csrfToken !== null) return _csrfToken;
  let token = "";
  try {
    const res = await fetch(`${BASE}/auth/csrf`, { method: "GET", credentials: "include" });
    token = res.ok ? ((await res.json()).csrf ?? "") : "";
  } catch {
    token = "";   // tolerate a network/auth blip — the backend no-ops CSRF when auth is off.
  }
  _csrfToken = token;
  return token;
}

// X-CSRF-Token header for a raw-fetch write that can't go through request() (e.g. the logout POST,
// which returns a 303 redirect rather than JSON). Empty object when no token is available (none-mode).
export async function csrfHeaders(): Promise<Record<string, string>> {
  const token = await csrfToken();
  return token ? { "X-CSRF-Token": token } : {};
}

// Attach X-CSRF-Token to a write request's headers (no-op for reads / when no token is available).
async function withCsrf(init: RequestInit): Promise<RequestInit> {
  if (!isWrite(init.method)) return init;
  const token = await csrfToken();
  if (!token) return init;
  return { ...init, headers: { ...(init.headers ?? {}), "X-CSRF-Token": token } };
}

// True when a response is a CSRF rejection (403 with a "CSRF:" detail) — signals a stale token.
async function isCsrfReject(res: Response): Promise<boolean> {
  if (res.status !== 403) return false;
  try { return String((await res.clone().json()).detail ?? "").toLowerCase().includes("csrf"); }
  catch { return false; }
}

export async function request<T>(path: string, init: RequestInit): Promise<T> {
  const send = async () =>
    fetch(`${BASE}${path}`, { ...(await withCsrf(init)), credentials: "include" });
  let res = await send();
  if (await isCsrfReject(res)) {   // token likely stale → refresh once and retry.
    _csrfToken = null;
    res = await send();
  }
  if (res.status === 401) {
    // Auth-enabled instance, not logged in → bounce to login, preserving where the user was headed
    // (a relative path only) so the server can return them here after login. The server validates
    // `next` as a same-origin path (open-redirect fence), so an untrusted value is harmless.
    const here = window.location.pathname + window.location.search;
    window.location.assign(`/api/auth/login?next=${encodeURIComponent(here)}`);
    throw new Error("unauthenticated");
  }
  if (!res.ok) {
    let detail = `${res.status}`;
    try { detail = (await res.json()).detail ?? detail; } catch { /* ignore */ }
    throw new Error(`API ${res.status}: ${detail}`);
  }
  return (await res.json()) as T;
}

// --- OAuth consent + connected apps --------------------------------------------------
// The in-app consent screen for the OAuth authorization-server flow. `client_name` and
// `redirect_host` are CLIENT-CONTROLLED (a DCR client self-asserts them), so the UI MUST render
// them as inert text — never as HTML — and the redirect host is the trustworthy "where will I be
// sent" signal the user should read (the name is just a self-asserted label).
export type ConsentDetails = {
  client_name: string; scope: string; scope_human: string; redirect_host: string; loopback: boolean;
};
export function getConsent(rid: string): Promise<ConsentDetails> {
  return request<ConsentDetails>(`/oauth/consent/${encodeURIComponent(rid)}`, { method: "GET" });
}
export function decideConsent(rid: string, approve: boolean): Promise<{ redirect_to: string }> {
  return request<{ redirect_to: string }>(`/oauth/consent/${encodeURIComponent(rid)}`,
    { method: "POST", body: JSON.stringify({ approve }), headers: { "Content-Type": "application/json" } });
}

export type ConnectedApp = { client_id: string; client_name: string; scope: string; granted_at: string };
export function listConnectedApps(): Promise<ConnectedApp[]> {
  return request<ConnectedApp[]>("/oauth/connected-apps", { method: "GET" });
}
export function disconnectApp(clientId: string): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>(`/oauth/connected-apps/${encodeURIComponent(clientId)}`, { method: "DELETE" });
}

export function listBrains(): Promise<Brain[]> {
  return request<Brain[]>("/brains", { method: "GET" });
}

export function getBrain(id: string): Promise<Brain> {
  return request<Brain>(`/brains/${id}`, { method: "GET" });
}

export function createBrain(name: string, description = ""): Promise<Brain> {
  return request<Brain>("/brains", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description }),
  });
}

// Permanently delete a brain and everything derived from it (sources, graph, embeddings, files).
// OWNER-only server-side (a non-owner → 404). The endpoint replies 204 (no JSON body), so this can't
// go through request() (which parses JSON) — raw fetch with the CSRF-then-retry dance, mirroring
// deleteConversation()/discardSource(). Irreversible: the UI gates it behind a type-the-name confirm.
export async function deleteBrain(brainId: string): Promise<void> {
  const send = async () => {
    const headers: Record<string, string> = {};
    const token = await csrfToken();
    if (token) headers["X-CSRF-Token"] = token;
    return fetch(`${BASE}/brains/${brainId}`, { method: "DELETE", credentials: "include", headers });
  };
  let res = await send();
  if (await isCsrfReject(res)) { _csrfToken = null; res = await send(); }
  if (!res.ok) throw new Error(`API ${res.status}`);
}

// Flip a brain's MCP auto-write posture (owner-only server-side). When on, agents ingesting
// through MCP write straight into the graph without the review gate — hence the confirm-on-enable
// UX. Returns the persisted state.
export function setBrainAutoWrite(brainId: string, enabled: boolean): Promise<{ auto_write: boolean }> {
  return request<{ auto_write: boolean }>(`/brains/${brainId}/auto-write`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
}

// --- Maintenance: the SAFE on-demand health check + per-finding prune -------------
// OWNER-gated server-side (a non-owner on a brain without curation_shared → 403; the panel handles
// that gracefully). Same POST /maintenance endpoint, discriminated by `kind`.

// lint — run the deterministic detectors, returning the findings (read-only; mutates nothing).
export function runLint(brainId: string): Promise<MaintenanceLintResult> {
  return request<MaintenanceLintResult>(`/brains/${brainId}/maintenance`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind: "lint" }),
  });
}

// prune — apply ONLY the human-approved findings (keyed on {kind, target_id}). Nothing applies
// without an explicit approve; report-only kinds are never applied even if listed.
export function runPrune(brainId: string, approved: ApprovedFinding[]): Promise<MaintenancePruneResult> {
  return request<MaintenancePruneResult>(`/brains/${brainId}/maintenance`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind: "prune", approved }),
  });
}

// history — recent maintenance runs for this brain ("recent activity"). SAME owner/curation gate
// as lint/prune (a non-owner without curation_shared → 403; the panel handles that gracefully).
export function getMaintenanceHistory(brainId: string, limit = 20): Promise<MaintenanceJobRow[]> {
  return request<MaintenanceJobRow[]>(`/brains/${brainId}/maintenance/history?limit=${limit}`, { method: "GET" });
}

// curation-activity — the who/when/why of recent knowledge decisions (supersede/merge/delete) for
// this brain. SAME owner/curation gate as lint/prune (a non-owner without curation_shared → 403; the
// panel hides the feed on any failure). Newest-first, capped.
export function getCurationActivity(brainId: string, limit = 20): Promise<CurateActivity[]> {
  return request<CurateActivity[]>(`/brains/${brainId}/curation-activity?limit=${limit}`, { method: "GET" });
}

// history-integrity — recompute the brain's tamper-evident hash-chain seal and report OK, or the
// first broken link. SAME owner/curation gate as the curate feed (a non-owner without curation_shared →
// 403; the panel renders a calm owner-managed note). Purely read-only.
export function getHistoryIntegrity(brainId: string): Promise<HistoryIntegrity> {
  return request<HistoryIntegrity>(`/brains/${brainId}/history-integrity`, { method: "GET" });
}

// Flip a brain's maintenance-sharing posture (owner-only server-side): when on, write-collaborators
// may also run maintenance. Mirrors setBrainAutoWrite. Returns the persisted state.
export function setCurationShared(brainId: string, enabled: boolean): Promise<{ curation_shared: boolean }> {
  return request<{ curation_shared: boolean }>(`/brains/${brainId}/curation-shared`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
}

// Flip a brain's per-stage model-editing sharing posture (owner-only server-side): when on, write-
// collaborators may also change the brain's per-stage models. Mirrors setCurationShared. Returns the
// persisted state.
export function setBrainModelsShared(brainId: string, enabled: boolean): Promise<{ models_shared: boolean }> {
  return request<{ models_shared: boolean }>(`/brains/${brainId}/models-shared`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
}

// Export a brain's entire portable bundle to disk (raw originals + markdown + wiki pages + the full
// knowledge export) under the brain's on-disk folder — the SAME bundle the CLI `stoa export` writes.
// OWNER-only server-side (a non-owner → 403/404). This is NOT a browser download: it materializes the
// on-disk bundle and returns the counts of what it wrote (nodes/edges/claims/…), which the UI surfaces.
// `format`: default (undefined) → the on-disk bundle, returning the ExportOut counts. "jsonld"
// → a JSON-LD / RDF serialization of the knowledge graph, returned as the JSON-LD document itself
// (a different response shape, so the overloads keep each caller's return type honest).
export function exportBrain(brainId: string): Promise<ExportOut>;
export function exportBrain(brainId: string, format: "jsonld"): Promise<JsonLdDocument>;
export function exportBrain(brainId: string, format?: "jsonld"): Promise<ExportOut | JsonLdDocument> {
  const qs = format ? `?format=${format}` : "";
  return request<ExportOut | JsonLdDocument>(`/brains/${brainId}/export${qs}`, { method: "POST" });
}

// Download a brain's entire portable bundle as a ZIP the user keeps on THEIR device — raw originals +
// processed markdown + wiki pages + the knowledge graph, the same bundle `export_full` assembles. The
// endpoint (POST /brains/{id}/export?format=zip) is OWNER-only server-side (a non-owner → 403) and
// replies with `application/zip` + a Content-Disposition filename. We fetch it WITH auth (the
// bearer/PAT/session travels via credentials + the CSRF token) and return the raw Blob for the caller
// to hand to downloadBlob() — NEVER a bare `<a href>` GET, which would drop the auth. Can't go through
// request() (which parses JSON), so this is a raw fetch with the CSRF-then-retry dance, mirroring
// discardSource().
export async function downloadBrainZip(brainId: string): Promise<Blob> {
  const send = async () => {
    const headers: Record<string, string> = {};
    const token = await csrfToken();
    if (token) headers["X-CSRF-Token"] = token;
    return fetch(`${BASE}/brains/${brainId}/export?format=zip`, {
      method: "POST", credentials: "include", headers,
    });
  };
  let res = await send();
  if (await isCsrfReject(res)) { _csrfToken = null; res = await send(); }
  if (!res.ok) throw new Error(`API ${res.status}`);
  return res.blob();
}

// Download a brain's strictly OKF-v0.2-conformant bundle as a ZIP the user keeps on THEIR device —
// concept pages (relative-markdown links, provenance frontmatter) + index.md + log.md, the wiki-only
// tree `export_okf_zip_bytes` assembles: Obsidian- and OKF-tool-ready. The endpoint (POST
// /brains/{id}/export?format=okf) is OWNER-only server-side (a non-owner → 403) and replies with
// `application/zip` + a Content-Disposition filename. Fetched WITH auth (bearer/PAT/session via
// credentials + the CSRF token) → the raw Blob for downloadBlob() to hand off, mirroring
// downloadBrainZip() exactly (never a bare `<a href>` GET, which would drop the auth).
export async function downloadBrainOkfZip(brainId: string): Promise<Blob> {
  const send = async () => {
    const headers: Record<string, string> = {};
    const token = await csrfToken();
    if (token) headers["X-CSRF-Token"] = token;
    return fetch(`${BASE}/brains/${brainId}/export?format=okf`, {
      method: "POST", credentials: "include", headers,
    });
  };
  let res = await send();
  if (await isCsrfReject(res)) { _csrfToken = null; res = await send(); }
  if (!res.ok) throw new Error(`API ${res.status}`);
  return res.blob();
}

// Re-embed an entire brain under a new embedder model (HTTP 202 → poll the job id).
export function reembedBrain(brainId: string, embedModelId: string): Promise<{ job_id: string }> {
  return request<{ job_id: string }>(`/brains/${brainId}/reembed`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ embed_model_id: embedModelId }),
  });
}

// Ingest/commit/reanalyze now run as background jobs: these return a job id (HTTP 202)
// to poll via getIngestJob() rather than the final result.

// Batch ingest: POST 1..N files in one request; returns one job id per file, in order.
export function ingestDocuments(
  brainId: string, files: File[],
  opts: { descriptions?: string[]; batchContext?: string; denoise?: boolean; review?: boolean } = {},
): Promise<IngestBatchAccepted> {
  const form = new FormData();
  for (const f of files) form.append("files", f);
  form.append("descriptions", JSON.stringify(opts.descriptions ?? []));
  form.append("batch_context", opts.batchContext ?? "");
  form.append("denoise", String(opts.denoise ?? true));
  form.append("review", String(opts.review ?? true));
  return request<IngestBatchAccepted>(`/brains/${brainId}/sources`, { method: "POST", body: form });
}

export function getIngestJob(jobId: string): Promise<IngestJob> {
  return request<IngestJob>(`/ingest-jobs/${jobId}`, { method: "GET" });
}

export function listIngestJobs(brainId: string): Promise<IngestJob[]> {
  return request<IngestJob[]>(`/brains/${brainId}/ingest-jobs`, { method: "GET" });
}

export function retryIngestJob(jobId: string): Promise<IngestJob> {
  return request<IngestJob>(`/ingest-jobs/${jobId}/retry`, { method: "POST" });
}

// Clear finished (status='done') ingest jobs from the activity list. Errors/in-flight are kept.
export function clearFinishedJobs(brainId: string): Promise<{ cleared: number }> {
  return request<{ cleared: number }>(`/brains/${brainId}/ingest-jobs/clear`, { method: "POST" });
}

// Sources analyzed but not yet saved (status='review'), so a navigated-away review can be resumed.
export function listAwaitingReview(brainId: string): Promise<AwaitingReview[]> {
  return request<AwaitingReview[]>(`/brains/${brainId}/awaiting-review`, { method: "GET" });
}

export function getReview(sourceId: string): Promise<StagedPlan> {
  return request<StagedPlan>(`/sources/${sourceId}/review`, { method: "GET" });
}

export function commitSource(
  sourceId: string,
  opts: {
    excludeEntities?: string[];
    excludeClaims?: string[];
    merges?: Record<string, string>;
    description?: string;
  } = {},
): Promise<IngestJobAccepted> {
  return request<IngestJobAccepted>(`/sources/${sourceId}/commit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      exclude_entities: opts.excludeEntities ?? [],
      exclude_claims: opts.excludeClaims ?? [],
      merges: opts.merges ?? {},
      // Send description only when the caller set it; omitting it (None server-side)
      // leaves the staged/auto description intact.
      ...(opts.description !== undefined ? { description: opts.description } : {}),
    }),
  });
}

export function reanalyzeSource(sourceId: string, instructions: string): Promise<IngestJobAccepted> {
  return request<IngestJobAccepted>(`/sources/${sourceId}/reanalyze`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ instructions }),
  });
}

export async function discardSource(sourceId: string): Promise<void> {
  const send = async () => {
    const headers: Record<string, string> = {};
    const token = await csrfToken();
    if (token) headers["X-CSRF-Token"] = token;
    return fetch(`/api/sources/${sourceId}/discard`, { method: "POST", credentials: "include", headers });
  };
  let res = await send();
  if (await isCsrfReject(res)) { _csrfToken = null; res = await send(); }
  if (!res.ok) throw new Error(`API ${res.status}`);
}

export function listPages(brainId: string): Promise<PageSummary[]> {
  return request<PageSummary[]>(`/brains/${brainId}/pages`, { method: "GET" });
}

export function getPage(brainId: string, path: string): Promise<PageDetail> {
  return request<PageDetail>(
    `/brains/${brainId}/pages/by-path?path=${encodeURIComponent(path)}`,
    { method: "GET" },
  );
}

export function getLog(brainId: string): Promise<LogEntry[]> {
  return request<LogEntry[]>(`/brains/${brainId}/log`, { method: "GET" });
}

// The INSTANCE-LEVEL, TOKEN-based self-host usage view (GET /usage): questions +
// documents this period + a REAL token-based guiding-$ estimate via the shared price map (the engine now
// records token usage). Owner-gated server-side (none-mode implicit owner passes). Rendered in the
// Settings "Usage" section via the shared UsageMeter — the SAME data/map the managed account meter reads.
export function getInstanceUsage(): Promise<UsageView> {
  return request<UsageView>(`/usage`, { method: "GET" });
}

// Deep-link target: a source's metadata + passages, so a `stoa_url` opens the source in-app.
export function getSourceDetail(brainId: string, sourceId: string): Promise<SourceDetail> {
  return request<SourceDetail>(`/brains/${brainId}/sources/${sourceId}`, { method: "GET" });
}

// --- Wiki tab: sources catalog + reader, concept detail + fact-history ---------------------

// The committed-sources catalog for a brain (Sources browser / tree / "Recently added").
export function listSources(brainId: string): Promise<SourceSummary[]> {
  return request<SourceSummary[]>(`/brains/${brainId}/sources`, { method: "GET" });
}

// A source's reader body for the Denoised/Raw toggle (defaults to the denoised variant).
export function getSourceContent(
  brainId: string, sourceId: string, variant: "denoised" | "raw" = "denoised",
): Promise<SourceContent> {
  return request<SourceContent>(
    `/brains/${brainId}/sources/${sourceId}/content?variant=${variant}`, { method: "GET" });
}

// Reader: the raw byte-serving download route. Returns a plain same-origin URL (through the
// same `${BASE}` proxy prefix as every other API call) — NOT a fetch, because the endpoint responds
// with `Content-Disposition: attachment`, so a browser navigating to it via a normal `<a href>`
// triggers a download of the untouched original. Used by the binary-original branch of the reader,
// where the text views can't render the bytes inline.
export function sourceRawUrl(brainId: string, sourceId: string): string {
  return `${BASE}/brains/${brainId}/sources/${sourceId}/raw`;
}

// Structured facts for a concept (cited claims, labeled relations/backlinks, built-from sources).
export function getConceptDetail(brainId: string, nodeId: string): Promise<ConceptDetail> {
  return request<ConceptDetail>(`/brains/${brainId}/concepts/${nodeId}`, { method: "GET" });
}

// A concept's fact-history timeline (newest-first).
export function getConceptHistory(brainId: string, nodeId: string): Promise<HistoryEvent[]> {
  return request<HistoryEvent[]>(`/brains/${brainId}/concepts/${nodeId}/history`, { method: "GET" });
}

// Concepts gallery listing (paged, optionally type-filtered).
export function listConcepts(
  brainId: string,
  opts: { type?: string; limit?: number; offset?: number } = {},
): Promise<ConceptsPage> {
  const p = new URLSearchParams();
  if (opts.type) p.set("type", opts.type);
  if (opts.limit != null) p.set("limit", String(opts.limit));
  if (opts.offset != null) p.set("offset", String(opts.offset));
  const qs = p.toString();
  return request<ConceptsPage>(`/brains/${brainId}/concepts${qs ? `?${qs}` : ""}`, { method: "GET" });
}

// Interactive graph data (adaptively bounded; ?focus + ?depth for expand-on-click).
export function getGraph(
  brainId: string,
  opts: { focus?: string; depth?: number } = {},
): Promise<GraphData> {
  const p = new URLSearchParams();
  if (opts.focus) p.set("focus", opts.focus);
  if (opts.depth != null) p.set("depth", String(opts.depth));
  const qs = p.toString();
  return request<GraphData>(`/brains/${brainId}/graph${qs ? `?${qs}` : ""}`, { method: "GET" });
}

// Unified Library search (lexical, type-delineated, brain-scoped).
export function searchLibrary(brainId: string, q: string, limit = 20): Promise<LibrarySearch> {
  const p = new URLSearchParams({ q, limit: String(limit) });
  return request<LibrarySearch>(`/brains/${brainId}/search?${p.toString()}`, { method: "GET" });
}

// Favorites: the caller's starred items in a brain, and a star/unstar toggle.
export function listFavorites(brainId: string): Promise<FavoriteItem[]> {
  return request<FavoriteItem[]>(`/brains/${brainId}/favorites`, { method: "GET" });
}
export function toggleFavorite(
  brainId: string, itemType: string, itemRef: string,
): Promise<FavoriteToggle> {
  return request<FavoriteToggle>(`/brains/${brainId}/favorites`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_type: itemType, item_ref: itemRef }),
  });
}

// Onboarding: server-side "first-run walkthrough finished" flag (survives a cache clear).
export function getOnboarding(): Promise<{ completed: boolean }> {
  return request<{ completed: boolean }>("/onboarding", { method: "GET" });
}
export function setOnboarding(completed: boolean): Promise<{ completed: boolean }> {
  return request<{ completed: boolean }>("/onboarding", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ completed }),
  });
}

// --- Conversations --------------------------------------------------------
// Durable chat threads the caller owns in a brain. All endpoints are owner/scope-guarded +
// thread-private server-side; the UI just consumes them. The list is newest-first (by updated_at).

// The caller's threads in a brain (newest-first) — powers the history sidebar.
export function listConversations(brainId: string): Promise<Conversation[]> {
  return request<Conversation[]>(`/brains/${brainId}/conversations`, { method: "GET" });
}

// Create an empty thread. `title` is optional — omitted entirely when unset (server derives one).
export function createConversation(brainId: string, title?: string): Promise<Conversation> {
  return request<Conversation>(`/brains/${brainId}/conversations`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(title !== undefined ? { title } : {}),
  });
}

// A thread's metadata + its ordered transcript (oldest-first) — loaded when a thread is reopened.
export function getConversationMessages(conversationId: string): Promise<ConversationTranscript> {
  return request<ConversationTranscript>(`/conversations/${conversationId}/messages`, { method: "GET" });
}

// Delete a thread. The endpoint replies 204 (no JSON body), so this can't go through request()
// (which parses JSON) — raw fetch with the CSRF-then-retry dance, mirroring discardSource().
export async function deleteConversation(conversationId: string): Promise<void> {
  const send = async () => {
    const headers: Record<string, string> = {};
    const token = await csrfToken();
    if (token) headers["X-CSRF-Token"] = token;
    return fetch(`${BASE}/conversations/${conversationId}`, { method: "DELETE", credentials: "include", headers });
  };
  let res = await send();
  if (await isCsrfReject(res)) { _csrfToken = null; res = await send(); }
  if (!res.ok) throw new Error(`API ${res.status}`);
}

export function ask(
  brainId: string, question: string,
  opts: { alsoBrainIds?: string[]; fileBack?: boolean; title?: string; model?: string; includeTrace?: boolean; conversationId?: string } = {},
): Promise<Answer> {
  return request<Answer>(`/brains/${brainId}/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      also_brain_ids: opts.alsoBrainIds ?? [],
      file_back: opts.fileBack ?? false,
      title: opts.title ?? "",
      model: opts.model || undefined,
      include_trace: opts.includeTrace ?? false,
      // Thread the turn into a conversation only when one is set — omitted entirely otherwise, so
      // the single-turn body is byte-identical to before.
      ...(opts.conversationId ? { conversation_id: opts.conversationId } : {}),
    }),
  });
}

// Parse one SSE event block ("event: X\ndata: Y") and dispatch to the handlers.
function dispatchSseEvent(raw: string, handlers: AskStreamHandlers) {
  let event = "message";
  let data = "";
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) {
      let v = line.slice(5);
      if (v.startsWith(" ")) v = v.slice(1);  // strip one optional leading space (SSE spec)
      data += data ? "\n" + v : v;            // multiple data: lines join with \n
    }
  }
  if (!data) return;
  if (event === "token") handlers.onToken(JSON.parse(data).t);
  else if (event === "done") {
    const d = JSON.parse(data);
    handlers.onDone({
      citations: (d.citations ?? []) as Citation[],
      embedderNote: d.embedder_note ?? "",
      retrievalNote: d.retrieval_note ?? "",
      sources: (d.sources ?? []) as SourceProvenance[],
      gapNote: d.gap_note ?? "",
      trace: (d.trace ?? null) as Answer["trace"],
    });
  }
  else if (event === "error") handlers.onError?.(JSON.parse(data).message ?? "error");
}

// Stream a chat answer token-by-token over SSE. Resolves when the stream ends; rejects on
// network error or abort (the caller distinguishes abort via handlers.signal).
export async function askStream(
  brainId: string, question: string,
  opts: { alsoBrainIds?: string[]; fileBack?: boolean; title?: string; model?: string; includeTrace?: boolean; conversationId?: string } = {},
  handlers: AskStreamHandlers,
): Promise<void> {
  const body = JSON.stringify({
    question,
    also_brain_ids: opts.alsoBrainIds ?? [],
    file_back: opts.fileBack ?? false,
    title: opts.title ?? "",
    model: opts.model || undefined,
    include_trace: opts.includeTrace ?? false,
    // Thread the turn into a conversation only when one is set — omitted entirely otherwise, so the
    // single-turn stream body stays byte-identical to today's behavior.
    ...(opts.conversationId ? { conversation_id: opts.conversationId } : {}),
  });
  const send = async () => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    const token = await csrfToken();
    if (token) headers["X-CSRF-Token"] = token;
    return fetch(`${BASE}/brains/${brainId}/ask/stream`, {
      method: "POST", credentials: "include", headers, body, signal: handlers.signal,
    });
  };
  let res = await send();
  if (await isCsrfReject(res)) { _csrfToken = null; res = await send(); }
  if (!res.ok || !res.body) throw new Error(`API ${res.status}`);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const raw = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      dispatchSseEvent(raw, handlers);
    }
  }
  if (buffer.trim()) dispatchSseEvent(buffer, handlers);
}
