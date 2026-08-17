import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, CheckCircle2, AlertCircle, ClipboardCheck, FileClock } from "lucide-react";
import { Button } from "@/components/ui/button";
import { IngestProgress } from "@/components/IngestProgress";
import { useActivityJobs } from "../hooks/useActivityJobs";
import { clearFinishedJobs, listAwaitingReview, retryIngestJob } from "../api/client";
import { buildFileRows, type FileRow } from "../lib/activityRows";

// One row per file. Text + tone derived from the file's lifecycle status.
function present(row: FileRow): { text: string; tone: "calm" | "done" | "attention" } {
  switch (row.status) {
    case "queued":          return { text: `Queued ${row.title}`, tone: "calm" };
    case "analyzing":       return { text: `Analyzing ${row.title}…`, tone: "calm" };
    case "saving":          return { text: `Saving ${row.title}…`, tone: "calm" };
    case "saved":           return { text: `Saved ${row.title}`, tone: "done" };
    case "awaiting_review": return { text: `${row.title} — analyzed, not yet saved`, tone: "calm" };
    case "error":           return { text: `${row.title}: ${row.detail ?? "Needs attention"}`, tone: "attention" };
  }
}

export function ActivityPanel({
  brainId,
  onResumeReview,
  onDiscardReview,
  activeReviewSourceId,
  justDispatched = false,
  dispatchedFiles = [],
  dispatchedReview = true,
}: {
  brainId: string;
  onResumeReview?: (sourceId: string) => void;
  onDiscardReview?: (sourceId: string, title: string) => void;
  activeReviewSourceId?: string | null;
  // The instant the user hits Analyze, before the async runner has inserted a job row, show
  // an immediate "analyzing" bridge (with the live stage checklist) so the user never stares at a
  // blank screen. Cleared by the caller once the real job(s) appear. While true we also boost the
  // poll cadence so the real row replaces the bridge within ~1–2s.
  justDispatched?: boolean;
  dispatchedFiles?: string[];
  dispatchedReview?: boolean;
}) {
  const { data: jobs = [] } = useActivityJobs(brainId, justDispatched);
  const qc = useQueryClient();

  const { data: awaiting = [] } = useQuery({
    queryKey: ["awaiting-review", brainId],
    queryFn: () => listAwaitingReview(brainId),
    refetchInterval: 4000,
  });

  const retry = useMutation({
    mutationFn: (jobId: string) => retryIngestJob(jobId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ingest-jobs", brainId] }),
  });
  const clear = useMutation({
    mutationFn: () => clearFinishedJobs(brainId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ingest-jobs", brainId] }),
  });

  const rows = buildFileRows(jobs, awaiting)
    // don't offer to re-open the review that's already open
    .filter((r) => !(r.status === "awaiting_review" && r.sourceId === activeReviewSourceId));

  // Bridge: no real job row has appeared yet, but the user just hit Analyze → show an immediate
  // analyzing row so the panel is visibly working (the real per-stage checklist takes over on the
  // first poll). Only when the panel would otherwise be empty of active work, to avoid a duplicate.
  const showBridge = justDispatched && !rows.some((r) => r.status === "analyzing" || r.status === "awaiting_review");

  if (rows.length === 0 && !showBridge) return null; // nothing to show ⇒ stay invisible
  const hasTerminal = rows.some((r) => r.status === "saved" || r.status === "error");

  return (
    <div className="rounded-md border border-border/60 bg-muted/20 p-3">
      <div className="mb-2 flex items-center justify-between">
        <p className="text-xs font-medium text-muted-foreground">Ingestion activity</p>
        {hasTerminal && (
          <Button size="sm" variant="ghost" className="h-6 px-2 text-xs"
            disabled={clear.isPending} onClick={() => clear.mutate()}>
            Clear completed
          </Button>
        )}
      </div>
      <ul className="space-y-2">
        {/* Immediate bridge — shown the instant Analyze is hit, before the runner inserts a job
            row. Renders the live analyzing checklist so the pipeline visualization appears at once. */}
        {showBridge && (
          <li data-testid="analyzing-bridge" className="space-y-2 text-sm">
            <div className="flex items-center gap-2">
              <Loader2 className="size-4 shrink-0 animate-spin text-muted-foreground" aria-hidden />
              <span className="text-muted-foreground">
                {dispatchedFiles.length === 1
                  ? `Analyzing ${dispatchedFiles[0]}…`
                  : `Analyzing ${dispatchedFiles.length || ""} file${dispatchedFiles.length === 1 ? "" : "s"}…`}
              </span>
            </div>
            <div className="pl-6">
              <IngestProgress kind="analyze" review={dispatchedReview} job={undefined} bare />
            </div>
          </li>
        )}
        {rows.map((row) => {
          const { text, tone } = present(row);
          return (
            <li key={row.key} className="space-y-2 text-sm">
              <div className="flex items-center gap-2">
                {row.status === "awaiting_review"
                  ? <FileClock className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                  : tone === "calm"
                    ? <Loader2 className="size-4 shrink-0 animate-spin text-muted-foreground" aria-hidden />
                    : tone === "done"
                      ? <CheckCircle2 className="size-4 shrink-0 text-success" aria-hidden />
                      : <AlertCircle className="size-4 shrink-0 text-destructive" aria-hidden />}
                <span className={tone === "attention" ? "text-destructive" : "text-muted-foreground"}>{text}</span>

                {row.status === "awaiting_review" && row.sourceId && (
                  <div className="ml-auto flex gap-1">
                    {onResumeReview && (
                      // Review is the primary next action on an awaiting-review row:
                      // give it a slick, obviously-actionable treatment (primary fill + a checklist
                      // glyph), not a faint secondary. It's what the user should click.
                      <Button size="sm" className="gap-1.5 shadow-sm"
                        onClick={() => onResumeReview(row.sourceId!)}>
                        <ClipboardCheck className="size-3.5" aria-hidden /> Review
                      </Button>
                    )}
                    {onDiscardReview && (
                      <Button size="sm" variant="danger" onClick={() => onDiscardReview(row.sourceId!, row.title)}>
                        Discard
                      </Button>
                    )}
                  </div>
                )}
                {row.status === "error" && row.isRetryable && row.retryJobId && (
                  <Button size="sm" variant="secondary" className="ml-auto"
                    disabled={retry.isPending && retry.variables === row.retryJobId}
                    onClick={() => retry.mutate(row.retryJobId!)}>
                    Retry
                  </Button>
                )}
              </div>

              {/* The per-stage pipeline checklist for the file currently being analyzed. Analyze
                  jobs run sequentially, so only one row is ever "analyzing" → at most one
                  expanded checklist at a time, keeping the panel calm for a multi-file batch. */}
              {row.status === "analyzing" && row.analyzeJob && (
                <div className="pl-6">
                  <IngestProgress kind="analyze" review={!!row.analyzeJob.review}
                    job={row.analyzeJob} bare />
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
