// Mirror of the backend canonical stage ids in backend/stoa/ingest/stages.py.
// These string ids are the contract between the backend (which writes IngestJob.stage)
// and this checklist. Keep the two in sync — backend/tests/test_stages.py guards the
// Python side; this file is the frontend side.

// Static, technically-accurate stage labels. The dynamic detail line (model id, counts)
// comes from the backend via IngestJob.detail; these are just the human action names.
export const STAGE_LABELS: Record<string, string> = {
  store_raw: "Storing original file",
  convert: "Converting document to markdown",
  describe: "Writing a short description",
  denoise: "Removing boilerplate text",
  chunk: "Splitting text into chunks",
  contextualize: "Adding context to each chunk",
  extract: "Extracting entities, relationships & claims",
  reconcile: "Reconciling against your brain",
  render_pages: "Drafting wiki pages",
  staging: "Preparing review",
  load_staged: "Loading staged plan",
  embed: "Embedding & saving to the graph",
};

// Ordered stage sequences per job kind — used to render the checklist. Mirrors the
// per-kind arrays in the backend stages module.
export const ANALYZE_STAGES = [
  "store_raw", "convert", "describe", "denoise", "chunk",
  "contextualize", "extract", "reconcile", "render_pages", "embed",
];
export const ANALYZE_REVIEW_STAGES = [
  "store_raw", "convert", "describe", "denoise", "chunk",
  "contextualize", "extract", "reconcile", "render_pages", "staging",
];
export const COMMIT_STAGES = ["load_staged", "embed"];
export const REANALYZE_STAGES = ["extract", "reconcile", "render_pages", "staging"];

/** The checklist a given job should display, by kind. For an analyze job we don't know
 *  up-front whether it's review or auto mode, so the caller passes `review`. */
export function stagesFor(kind: string, review: boolean): string[] {
  if (kind === "commit") return COMMIT_STAGES;
  if (kind === "reanalyze") return REANALYZE_STAGES;
  return review ? ANALYZE_REVIEW_STAGES : ANALYZE_STAGES;
}

export function stageLabel(id: string): string {
  return STAGE_LABELS[id] ?? id;
}

/** Pull the model id out of a stage detail string — the part after "via " (e.g.
 *  "embedding chunks 4/12 · via amazon.titan-embed-text-v2:0" → "amazon.titan-embed-text-v2:0").
 *  Returns "" for non-model stages, which have no "via" segment. */
export function modelFromDetail(detail: string): string {
  const m = detail.match(/via\s+(.+?)\s*$/);
  return m ? m[1] : "";
}
