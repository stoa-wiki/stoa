import type { AwaitingReview, IngestJob } from "../api/types";

export type FileStatus =
  | "queued" | "analyzing" | "awaiting_review" | "saving" | "saved" | "error";

// One row per FILE, derived from the file's jobs (grouped by source_id) plus whether the source
// is awaiting review. Replaces the old one-row-per-job model.
export interface FileRow {
  key: string;              // stable React key (source_id, else the analyze job id)
  sourceId: string | null;  // null only for a just-dispatched job before its Source exists
  title: string;            // filename
  status: FileStatus;
  detail?: string;          // error message when status === "error"
  retryJobId?: string;      // job id to retry when status === "error"
  isRetryable: boolean;
  // The analyze job backing this row (when present) — carries the live stage/step/detail the
  // panel renders as an inline progress checklist while the file is "analyzing".
  analyzeJob?: IngestJob;
}

// Lower rank = shown first. Action-needed at top, saved at the bottom.
const RANK: Record<FileStatus, number> = {
  awaiting_review: 0, error: 1, saving: 2, analyzing: 3, queued: 4, saved: 5,
};

interface Group {
  sourceId: string | null;
  key: string;
  jobs: IngestJob[];
  awaiting: boolean;
  title: string;
}

export function buildFileRows(jobs: IngestJob[], awaiting: AwaitingReview[]): FileRow[] {
  const groups = new Map<string, Group>();

  const ensure = (key: string, sourceId: string | null): Group => {
    let g = groups.get(key);
    if (!g) { g = { sourceId, key, jobs: [], awaiting: false, title: "" }; groups.set(key, g); }
    return g;
  };

  for (const job of jobs) {
    // Group by source_id once it exists; before that (early pending), key by job id so the file
    // still shows as Queued. Title comes from the analyze job (commit/reanalyze carry none).
    // Known transient: a just-dispatched job keyed by job_id won't merge with its later
    // source_id-keyed group until the next poll shows its source_id — so the panel may briefly
    // show two rows for one file. Self-heals within one ~2s poll cycle; don't "fix" by force.
    const key = job.source_id ?? job.job_id;
    const g = ensure(key, job.source_id ?? null);
    g.jobs.push(job);
    if (job.title?.trim()) g.title = job.title.trim();
  }

  for (const a of awaiting) {
    const g = ensure(a.source_id, a.source_id);
    g.awaiting = true;
    if (!g.title && a.title?.trim()) g.title = a.title.trim();
  }

  const rows: FileRow[] = [];
  for (const g of groups.values()) {
    const has = (kind: string, ...statuses: string[]) =>
      g.jobs.some((j) => j.kind === kind && statuses.includes(j.status));
    const errored = g.jobs.find((j) => j.status === "error");
    const analyzeCommittedDone = g.jobs.some(
      (j) => j.kind === "analyze" && j.status === "done" && j.result?.committed === true);

    let status: FileStatus;
    if (errored) status = "error";
    else if (has("commit", "pending", "running", "retrying")) status = "saving";
    else if (has("commit", "done") || analyzeCommittedDone) status = "saved";
    else if (g.awaiting
             || g.jobs.some((j) => j.kind === "analyze" && j.status === "done" && j.result?.committed === false))
      status = "awaiting_review";
    else if (has("analyze", "running", "retrying")) status = "analyzing";
    else status = "queued";

    rows.push({
      key: g.key,
      sourceId: g.sourceId,
      title: g.title || "(file)",
      status,
      detail: errored?.error_detail ?? undefined,
      retryJobId: errored?.job_id,
      isRetryable: !!errored?.is_retryable,
      analyzeJob: g.jobs.find((j) => j.kind === "analyze"),
    });
  }

  return rows.sort((a, b) =>
    RANK[a.status] - RANK[b.status] || a.title.localeCompare(b.title));
}
