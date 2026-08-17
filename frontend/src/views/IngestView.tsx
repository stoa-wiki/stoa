import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { motion } from "motion/react";
import { CheckCircle2, FileText, Info, Loader2, Sparkles, Trash2, Upload, X } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from "@/components/ui/accordion";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { ActivityPanel } from "@/components/ActivityPanel";
import { SaveDelight } from "@/components/patterns/SaveDelight";
import { ConfirmDisableReviewDialog } from "@/components/ConfirmDisableReviewDialog";
import { ConfirmDiscardDialog } from "@/components/ConfirmDiscardDialog";
import { IngestProgress } from "@/components/IngestProgress";
import { Stack } from "@/components/primitives/Stack";
import {
  commitSource, discardSource, getReview, ingestDocuments, reanalyzeSource,
} from "../api/client";
import type { IngestJob, IngestResult, StagedEntity, StagedPlan } from "../api/types";
import { useIngestJob } from "../hooks/useIngestJob";
import { useActivityJobs } from "../hooks/useActivityJobs";
import { useBrainState } from "../state/BrainContext";

// An active background job plus the local context needed to render its checklist and to
// route its terminal result to the right place. Analyze is no longer tracked here — batch
// analyze jobs are surfaced by the ActivityPanel, and review is entered from there.
interface ActiveJob {
  id: string;
  kind: "commit" | "reanalyze";
  review: boolean; // which checklist to show (review vs auto)
}

// A labelled field: a label (+ optional description) above its control. Replaces
// Cloudscape's <FormField>.
function Field({
  label,
  description,
  children,
}: {
  label: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <Label>{label}</Label>
      {description && <p className="text-sm text-muted-foreground">{description}</p>}
      {children}
    </div>
  );
}

// The design's dropzone: a real drag-and-drop target (dragover restyles to accent + accent-soft)
// that also click-opens the OS file picker. The hidden <input> keeps aria-label="file" + the
// magic-link testid (`add-source-upload`) so the remote-ingest deep-link (?upload=1) still lands
// here. Resilient: only accepts actual files; a drop with none is a no-op (no crash).
function Dropzone({ onFiles }: { onFiles: (files: File[]) => void }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const take = (list: FileList | null | undefined) => {
    const files = Array.from(list ?? []);
    if (files.length) onFiles(files);
  };
  return (
    <div
      role="button"
      tabIndex={0}
      aria-label="Add documents by dropping or browsing"
      onClick={() => inputRef.current?.click()}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); inputRef.current?.click(); } }}
      onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); take(e.dataTransfer?.files); }}
      className={
        "cursor-pointer rounded-2xl border-[1.5px] border-dashed px-6 py-10 text-center transition-colors focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 " +
        (drag ? "border-primary bg-primary-soft" : "border-line-strong bg-card hover:border-primary/40")
      }
    >
      <div className="mx-auto mb-3 grid size-[52px] place-items-center rounded-[14px] bg-secondary text-primary">
        <Upload className="size-6" aria-hidden />
      </div>
      <div className="text-[15px] font-semibold">Drop files here, or click to browse</div>
      <div className="mt-1 text-xs text-muted-foreground">
        PDF · DOCX · TXT · MD · EML · transcripts · and more
      </div>
      {/* data-testid is the MCP remote-ingest magic link's deep-link target: the ?upload=1
          link lands here so an agent's user can pick the file to upload. */}
      <input
        ref={inputRef}
        aria-label="file"
        data-testid="add-source-upload"
        type="file"
        multiple
        className="hidden"
        onChange={(e) => { take(e.target.files); e.target.value = ""; }}
      />
    </div>
  );
}

// A labeled toggle row — label + one-line hint on the left, Switch on the right (the design's
// ToggleRow). The Switch gets its accessible name via aria-labelledby (buttons aren't labelable).
function ToggleRow({
  id, label, hint, checked, onChange,
}: {
  id: string; label: string; hint: string; checked: boolean; onChange: (v: boolean) => void;
}) {
  return (
    <div className="flex items-center gap-3.5 py-3">
      <div className="min-w-0 flex-1">
        <div id={`${id}-label`} className="text-[13.5px] font-medium">{label}</div>
        <div className="mt-0.5 text-xs leading-snug text-muted-foreground">{hint}</div>
      </div>
      <Switch id={id} checked={checked} onCheckedChange={onChange} aria-labelledby={`${id}-label`} />
    </div>
  );
}

// Effective merge map (entity name → target node id) from the staged plan, the confidence
// threshold (a candidate at/above it pre-selects to merge), and explicit user overrides
// (null = "keep separate" even if above threshold; a string = force-merge to that node id).
function computeMerges(
  plan: StagedPlan | undefined,
  threshold: number,
  overrides: Map<string, string | null>,
): Record<string, string> {
  const merges: Record<string, string> = {};
  if (!plan) return merges;
  for (const entity of Object.values(plan.groups).flat()) {
    if (overrides.has(entity.name)) {
      const forced = overrides.get(entity.name);
      if (forced) merges[entity.name] = forced;
      continue;
    }
    const top = entity.candidates[0];
    if (top && top.confidence >= threshold) merges[entity.name] = top.node_id;
  }
  return merges;
}

// Message for the resolve step when there are no ambiguous look-alikes to judge. Reflects what
// actually happened: entities that exact-match existing ones were linked automatically (an
// "update"); the rest are genuinely new to the brain. Exact/alias matches never become
// look-alikes by design, so "no look-alikes" is the expected (good) outcome — say so plainly.
function allClearMessage(plan: StagedPlan): string {
  const updated = plan.updated_entities;
  if (updated > 0) {
    const n = updated === 1 ? "1 entity" : `${updated} entities`;
    return `No look-alikes to resolve — ${n} matched what's already in your brain and will be updated automatically.`;
  }
  return "No look-alikes found — these entities are new to your brain. Nothing to merge.";
}

export function IngestView() {
  const navigate = useNavigate();
  const { id: routeBrainId } = useParams<{ id?: string }>();
  const { activeBrainId, setActiveBrainId, consumePendingFiles } = useBrainState();
  // URL-first (the scoped /brains/:id/ingest route — complete, reload/login-safe), active-brain
  // fallback (the top-level /ingest sidebar entry — unchanged, still lets the user pick).
  const brainId = routeBrainId ?? activeBrainId;
  // On the scoped route, mirror the brain into the active-brain context so the sidebar highlight and
  // the Chat/Wiki tabs stay coherent if the user navigates onward. Keep the setter in a REF so the
  // effect depends ONLY on routeBrainId: `setActiveBrainId` is recreated each render and writes a
  // fresh combinedBrainIds array, so depending on it directly would re-fire → re-render → infinite
  // loop (the exact trap BrainWorkspace documents + dodges the same way).
  const setActiveRef = useRef(setActiveBrainId);
  setActiveRef.current = setActiveBrainId;
  useEffect(() => { if (routeBrainId) setActiveRef.current(routeBrainId); }, [routeBrainId]);
  const qc = useQueryClient();
  // Upload queue: each file with an optional per-file description, submitted as one batch.
  const [queue, setQueue] = useState<{ file: File; description: string }[]>([]);

  // Surface 3 hand-off: files the user picked IN PLACE via the composer's "+" are staged in
  // BrainContext; drain them into the queue on mount (once) so they land in the same denoise/review
  // flow. Ref-keep the drainer so the effect fires exactly once (StrictMode-safe, no re-queue).
  const consumeRef = useRef(consumePendingFiles);
  consumeRef.current = consumePendingFiles;
  const drainedRef = useRef(false);
  useEffect(() => {
    if (drainedRef.current) return;
    drainedRef.current = true;
    const files = consumeRef.current();
    if (files.length) setQueue((q) => [...q, ...files.map((file) => ({ file, description: "" }))]);
  }, []);
  const [batchContext, setBatchContext] = useState("");
  const [confirmDisableReview, setConfirmDisableReview] = useState(false);
  // Editable one-line description shown in the review step (seeded from the staged plan).
  const [reviewDescription, setReviewDescription] = useState("");
  const [denoise, setDenoise] = useState(true);
  const [review, setReview] = useState(true);

  // After an upload: either committed straight away, or staged for review.
  const [committed, setCommitted] = useState<IngestResult | null>(null);
  const [reviewSourceId, setReviewSourceId] = useState<string | null>(null);
  const [discardTarget, setDiscardTarget] =
    useState<{ sourceId: string; title: string; entityCount?: number; claimCount?: number } | null>(null);

  // The in-flight background job (analyze / commit / reanalyze), polled until terminal.
  const [activeJob, setActiveJob] = useState<ActiveJob | null>(null);
  const [jobError, setJobError] = useState<string | null>(null);
  // The instant Analyze is hit, remember what was dispatched so the ActivityPanel can show an
  // immediate analyzing bridge (with the stage checklist) before the runner inserts a job row. This
  // clears once a real analyzing/awaiting-review row exists for the batch (see the effect below).
  const [dispatched, setDispatched] = useState<{ files: string[]; review: boolean } | null>(null);

  // review-panel state
  const [excludedEntities, setExcludedEntities] = useState<Set<string>>(new Set());
  const [excludedClaims, setExcludedClaims] = useState<Set<string>>(new Set());
  const [instructions, setInstructions] = useState("");
  // Entity-resolution: confidence threshold (%) at/above which a candidate is pre-selected to
  // merge, plus explicit per-entity user overrides (entity name → merge | separate).
  const [mergeThreshold, setMergeThreshold] = useState(90);
  const [mergeOverrides, setMergeOverrides] = useState<Map<string, string | null>>(new Map());

  const reset = () => {
    setCommitted(null); setReviewSourceId(null); setQueue([]); setBatchContext("");
    setActiveJob(null); setJobError(null); setDispatched(null);
    setExcludedEntities(new Set()); setExcludedClaims(new Set()); setInstructions("");
    setMergeThreshold(90); setMergeOverrides(new Map());
  };

  const jobQuery = useIngestJob(activeJob?.id ?? null);
  const job = jobQuery.data;

  // Once the async runner has inserted a real analyze/review job for the dispatched batch, the
  // ActivityPanel renders the actual per-file checklist, so we drop the immediate bridge. We watch
  // the same ingest-jobs list the panel reads (boosted poll while dispatched) and clear on any
  // analyze row appearing (or an awaiting-review source). Also clear on a stuck-open safety timeout.
  const activityJobs = useActivityJobs(brainId, !!dispatched).data ?? [];
  useEffect(() => {
    if (!dispatched) return;
    const hasRealRow = activityJobs.some((j) => j.kind === "analyze");
    if (hasRealRow) setDispatched(null);
  }, [dispatched, activityJobs]);

  const reviewQuery = useQuery({
    queryKey: ["review", reviewSourceId],
    queryFn: () => getReview(reviewSourceId!),
    enabled: !!reviewSourceId,
  });

  // React once each background job (commit / reanalyze) reaches a terminal state, routing its
  // result. Analyze is not tracked here — its progress/result lives in the ActivityPanel.
  useEffect(() => {
    // pending/running/retrying are all in-flight — keep waiting (retrying === auto-retry after a transient error).
    if (!activeJob || !job || job.status === "pending" || job.status === "running" || job.status === "retrying") return;
    if (job.status === "error") {
      setJobError(job.error_detail || "Something went wrong. Try again.");
      setActiveJob(null);
      return;
    }
    // status === "done"
    const kind = activeJob.kind;
    setActiveJob(null);
    if (kind === "commit") {
      setReviewSourceId(null);
      setCommitted(job.result!);
      refreshActivity();  // commit finished → flip the panel's row to "Saved {file}" now
    } else if (kind === "reanalyze") {
      setExcludedEntities(new Set()); setExcludedClaims(new Set());
      setMergeOverrides(new Map());
      reviewQuery.refetch();
    }
  }, [activeJob, job, reviewQuery]);

  // Seed the editable description from the staged plan whenever a review loads.
  useEffect(() => {
    if (reviewQuery.data) setReviewDescription(reviewQuery.data.description ?? "");
  }, [reviewQuery.data]);

  const startJob = (kind: ActiveJob["kind"], reviewMode: boolean) =>
    (accepted: { job_id: string }) => {
      setJobError(null);
      setActiveJob({ id: accepted.job_id, kind, review: reviewMode });
    };

  // Dispatch the queued files as one batch, then hand off to the ActivityPanel for progress and
  // review entry. We don't track an analyze job locally — the form resets immediately.
  const ingestMut = useMutation({
    mutationFn: () => ingestDocuments(brainId!, queue.map((q) => q.file), {
      descriptions: queue.map((q) => q.description),
      batchContext, denoise, review,
    }),
    // Capture the dispatched batch BEFORE clearing the queue so the immediate analyzing bridge
    // knows the file names + mode; the ActivityPanel shows it at once (no blank-screen dead time).
    onMutate: () => {
      setDispatched({ files: queue.map((q) => q.file.name), review });
    },
    onSuccess: () => {
      setQueue([]); setBatchContext("");
      qc.invalidateQueries({ queryKey: ["ingest-jobs", brainId] });
      qc.invalidateQueries({ queryKey: ["awaiting-review", brainId] });
    },
    onError: () => setDispatched(null),  // dispatch failed → drop the bridge, show the error below
  });
  const reanalyzeMut = useMutation({
    mutationFn: () => reanalyzeSource(reviewSourceId!, instructions),
    onSuccess: startJob("reanalyze", true),
  });
  // When a review is resolved (committed or discarded), the source leaves status='review' and a
  // commit job appears. Refresh BOTH the activity panel's job list AND the awaiting-review query
  // so the row updates at once — the panel stops polling once jobs are terminal, so without this
  // it would otherwise show a stale "awaiting review" row until the user navigates away.
  const refreshActivity = () => {
    qc.invalidateQueries({ queryKey: ["ingest-jobs", brainId] });
    qc.invalidateQueries({ queryKey: ["awaiting-review", brainId] });
  };

  const commitMut = useMutation({
    mutationFn: () => commitSource(reviewSourceId!, {
      excludeEntities: [...excludedEntities], excludeClaims: [...excludedClaims],
      merges: computeMerges(reviewQuery.data, mergeThreshold, mergeOverrides),
      description: reviewDescription,
    }),
    onSuccess: (accepted) => { refreshActivity(); startJob("commit", true)(accepted); },
  });
  const discardMut = useMutation({
    mutationFn: (sourceId: string) => discardSource(sourceId),
    onSuccess: (_d, sourceId) => {
      refreshActivity();
      if (sourceId === reviewSourceId) reset();  // if we discarded the open review, go back to the form
      setDiscardTarget(null);
    },
  });

  if (!brainId) return <p className="p-6 text-muted-foreground">Select a brain to ingest into.</p>;

  // True while a job is dispatching (mutation pending) or running (being polled).
  const commitRunning = commitMut.isPending || (!!activeJob && activeJob.kind === "commit");
  const reanalyzeRunning = reanalyzeMut.isPending
    || (!!activeJob && activeJob.kind === "reanalyze");

  const showForm = !reviewSourceId && !committed;

  return (
    <div className="mx-auto max-w-3xl px-5 pb-16 pt-6">
    <Stack size="l">
      {/* Quiet status of recent ingest jobs — renders nothing unless there's activity. Pinned to
          the top so progress and resumable/discardable reviews are the first thing seen. Also
          surfaces staged-but-not-saved sources so a navigated-away review can be resumed. */}
      <ActivityPanel
        brainId={brainId}
        onResumeReview={setReviewSourceId}
        onDiscardReview={(sourceId, title) => setDiscardTarget({ sourceId, title })}
        activeReviewSourceId={reviewSourceId}
        justDispatched={!!dispatched}
        dispatchedFiles={dispatched?.files ?? []}
        dispatchedReview={dispatched?.review ?? true}
      />

      {/* Non-visual (portal-rendered) confirmation dialogs — placed here for readability. */}
      <ConfirmDisableReviewDialog
        open={confirmDisableReview}
        onConfirm={() => { setReview(false); setConfirmDisableReview(false); }}
        onCancel={() => setConfirmDisableReview(false)}
      />
      <ConfirmDiscardDialog
        open={!!discardTarget}
        title={discardTarget?.title ?? ""}
        entityCount={discardTarget?.entityCount}
        claimCount={discardTarget?.claimCount}
        onConfirm={() => discardTarget && discardMut.mutate(discardTarget.sourceId)}
        onCancel={() => setDiscardTarget(null)}
      />

      {showForm && (
        <Stack size="l">
          <div>
            <h1 className="font-display text-2xl">Add to your brain</h1>
            <p className="mt-1 text-sm text-ink-soft">
              Drop in anything you read. stoa reads each file, extracts the knowledge, and shows you
              exactly what it found — <b className="text-foreground">nothing enters your brain until you approve.</b>
            </p>
          </div>

          {/* Dropzone — a real drag-and-drop target (dragover restyles to accent) that also click-
              opens the OS file picker. The hidden <input> keeps aria-label="file" + the magic-
              link testid so the remote-ingest deep-link (?upload=1) still lands here. */}
          <Dropzone
            onFiles={(files) =>
              setQueue((q) => [...q, ...files.map((file) => ({ file, description: "" }))])}
          />

          {queue.length > 0 && (
            /* When files are queued, the queue is the current focus, so make it POP: a raised,
               accent-framed panel (primary-soft wash + a left accent spine + a lift shadow) that
               visually separates the "ready to analyze" batch from the calm dropzone above it. */
            <motion.div
              data-testid="ingest-queue"
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              className="rounded-[var(--radius-lg)] border border-primary/30 border-l-[3px] border-l-primary bg-primary-soft/40 p-4 shadow-[var(--shadow-md)]"
            >
            <Stack size="s">
              <div className="flex items-center gap-2">
                <span className="grid size-6 place-items-center rounded-full bg-primary text-[11px] font-semibold text-primary-foreground">
                  {queue.length}
                </span>
                <span className="text-[13px] font-semibold text-foreground">
                  {queue.length === 1 ? "file ready to analyze" : "files ready to analyze"}
                </span>
              </div>
              {queue.map((item, i) => (
                /* Mobile: stack — [icon · name · remove] on row 1, the description Input full-width
                   below (three controls on one 360px line left the Input near-unusable). `order-*`
                   reflows a SINGLE flex row (no duplicated controls); `sm:` restores the desktop
                   one-liner unchanged. */
                <div key={`${item.file.name}-${i}`}
                  className="flex flex-wrap items-center gap-2.5 rounded-[var(--radius)] border border-border bg-card px-3 py-2.5 shadow-sm sm:flex-nowrap">
                  <FileText className="order-1 size-4 shrink-0 text-primary sm:order-none" aria-hidden />
                  <span className="order-2 min-w-0 flex-1 truncate text-sm font-medium sm:order-none sm:max-w-[38%] sm:flex-none">{item.file.name}</span>
                  <Input
                    aria-label={`description for ${item.file.name}`}
                    className="order-4 h-8 w-full text-sm sm:order-none sm:flex-1"
                    placeholder="Description / context (optional)"
                    value={item.description}
                    onChange={(e) => setQueue((q) =>
                      q.map((it, j) => (j === i ? { ...it, description: e.target.value } : it)))}
                  />
                  <Button variant="ghost" size="sm" aria-label={`remove ${item.file.name}`}
                    className="order-3 shrink-0 sm:order-none"
                    onClick={() => setQueue((q) => q.filter((_, j) => j !== i))}>
                    <X className="size-3.5" aria-hidden />
                  </Button>
                </div>
              ))}
              <p className="text-xs text-muted-foreground">No description? stoa writes one for you.</p>

              {/* Shared context only makes sense for a multi-file batch — for a single file the
                  per-file "Description / context" field above already is that file's context, so
                  asking again would be redundant. */}
              {queue.length > 1 && (
                <Field
                  label={`Context for all ${queue.length} files (optional)`}
                  description="What connects these files? e.g. '2024 board minutes'.">
                  <Textarea value={batchContext} rows={2}
                    onChange={(e) => setBatchContext(e.target.value)}
                    placeholder="Shared context applied to every file" />
                </Field>
              )}

              {/* Ingest controls — how stoa should handle these files. Design's two ToggleRows:
                  label + one-line hint on the left, Switch on the right. Switches render a
                  <button role="switch"> (not labelable), so an accessible name comes via
                  aria-labelledby rather than <label htmlFor> click-forwarding. */}
              <div className="mt-2 rounded-[var(--radius)] border border-border bg-card px-4 shadow-sm">
                <ToggleRow
                  id="denoise" label="Denoise" checked={denoise} onChange={setDenoise}
                  hint="Strip repetitive boilerplate — headers/footers — before extraction. Usually best left on."
                />
                <div className="h-px bg-border" />
                <ToggleRow
                  id="review" label="Review before saving" checked={review}
                  hint="Inspect what stoa found before it enters your brain. Turn off to save automatically."
                  onChange={(next) => { if (!next) setConfirmDisableReview(true); else setReview(true); }}
                />
              </div>

              <div className="mt-1 flex items-center gap-3">
                <motion.div whileTap={{ scale: 0.97 }}>
                  <Button disabled={queue.length === 0 || ingestMut.isPending} onClick={() => ingestMut.mutate()}>
                    {ingestMut.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />}
                    <Sparkles className="size-4" aria-hidden />
                    {review ? "Analyze" : "Ingest"} {plural(queue.length, "file")}
                  </Button>
                </motion.div>
                <span className="text-xs text-muted-foreground">
                  {review
                    ? "stoa reads them, then hands you a review — no surprises."
                    : "stoa reads them and saves automatically — you can re-review anytime."}
                </span>
              </div>
              {ingestMut.isError && <p className="text-sm text-destructive">Ingestion failed. Try again.</p>}
            </Stack>
            </motion.div>
          )}
        </Stack>
      )}

      {/* REVIEW: analyzed but not saved — inspect, refine, then approve/discard. */}
      {reviewSourceId && (
        <ReviewPanel
          plan={reviewQuery.data}
          loading={reviewQuery.isLoading || reanalyzeRunning}
          reanalyzing={reanalyzeRunning} committing={commitRunning}
          job={job}
          description={reviewDescription} setDescription={setReviewDescription}
          excludedEntities={excludedEntities} setExcludedEntities={setExcludedEntities}
          excludedClaims={excludedClaims} setExcludedClaims={setExcludedClaims}
          instructions={instructions} setInstructions={setInstructions}
          mergeThreshold={mergeThreshold} setMergeThreshold={setMergeThreshold}
          mergeOverrides={mergeOverrides} setMergeOverrides={setMergeOverrides}
          onReanalyze={() => reanalyzeMut.mutate()}
          onApprove={() => commitMut.mutate()}
          onDiscard={() => setDiscardTarget({
            sourceId: reviewSourceId!,
            title: "this source",
            entityCount: reviewQuery.data ? Object.values(reviewQuery.data.groups).flat().length : undefined,
            claimCount: reviewQuery.data?.total_claims,
          })}
          approving={commitRunning}
          discarding={discardMut.isPending && discardMut.variables === reviewSourceId}
          error={commitMut.isError || reanalyzeMut.isError ? jobError ?? "Something went wrong. Try again." : null}
        />
      )}

      {/* COMMITTED — the "it's in your brain" delight (ported from the design's SavedView). */}
      {committed && (
        <div className="py-8 text-center">
          <SaveDelight className="mx-auto mb-4" />
          <h2 className="font-display text-2xl">It's in your brain.</h2>
          <CommittedSummary result={committed} />
          <div className="mt-6 flex justify-center gap-2.5">
            <Button onClick={() => navigate(`/brains/${brainId}?tab=interact`)}>
              <Sparkles className="size-4" aria-hidden /> Ask about it
            </Button>
            {/* "Add more" is a real next step, so give it a prominent secondary treatment
                (not a faint ghost) with its own affordance. */}
            <Button variant="secondary" onClick={reset}>
              <Upload className="size-4" aria-hidden /> Add more
            </Button>
          </div>
        </div>
      )}
    </Stack>
    </div>
  );
}

// "1 thing" / "2 things" / "0 things" — count first, pluralized noun.
function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

// The post-commit "It's in your brain." tally. This is the honesty payoff, so the "new
// concepts" number has to be the TRUE-new count. Part B may silently merge a plan-"new" node into
// one a sibling/concurrent writer created first; the backend digest still reports that node in
// new_entities (the plan wasn't mutated) but counts it in merged_from_siblings. So the honest
// new-concept count is (new_entities − merged_from_siblings), with a "· N merged into existing"
// clause surfacing the dedup. When nothing merged (the common case) the line reads EXACTLY as
// before — no behavior change. Exported for unit testing the merged/no-merge branches.
// Counts are run through the shared `plural()` so the line reads grammatically at n=1
// ("1 new concept", "1 claim", "1 page"), not the old always-plural "1 new concepts"; 0 stays plural.
export function CommittedSummary({ result }: { result: IngestResult }) {
  const merged = result.merged_from_siblings ?? 0;
  const trueNew = Math.max(0, result.new_entities - merged);
  return (
    <p className="mt-2 text-sm text-ink-soft">
      <b>{plural(trueNew, "new concept")}</b>
      {merged > 0 && <> · {merged} merged into existing</>} · {result.updated_entities} updated ·{" "}
      {plural(result.new_claims, "claim")} · {plural(result.pages_written, "page")}
    </p>
  );
}

// Smoothly scroll a section into view by id (review sections carry stable ids).
function jumpTo(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

// A glanceable summary of everything about to be saved. Each count is a jump-link to the
// section it summarizes, so the reviewer gets the whole shape in one look before drilling in.
// The merges count is live — it tracks the resolve-step slider.
function ReviewSummary(props: {
  plan: StagedPlan;
  keptEntities: number;
  mergeCount: number;
  hasCandidates: boolean;
}) {
  const { plan, keptEntities, mergeCount, hasCandidates } = props;

  // A clickable segment that jumps to a section; plain text when there's no target.
  const Seg = ({ to, children }: { to?: string; children: React.ReactNode }) =>
    to ? (
      <button type="button" onClick={() => jumpTo(to)}
        className="underline-offset-2 hover:underline focus-visible:underline focus-visible:outline-none">
        {children}
      </button>
    ) : (
      <span className="text-muted-foreground">{children}</span>
    );

  return (
    <div data-testid="review-summary"
      className="flex flex-wrap items-center gap-x-1.5 gap-y-1 rounded-lg bg-muted/40 px-3 py-2 text-sm">
      <span className="font-medium">Ready to save:</span>
      <Seg to="entities-section"><b>{plural(keptEntities, "entity", "entities")}</b></Seg>
      <span className="text-muted-foreground">
        ({plural(plan.new_entities, "new", "new")}
        {hasCandidates && <> · <Seg to="resolve-lookalikes">{plural(mergeCount, "merge suggested", "merges suggested")}</Seg></>}
        {" · "}{plural(plan.updated_entities, "update")})
      </span>
      <span className="text-muted-foreground">·</span>
      <Seg to="entities-section">{plural(plan.total_claims, "claim")}</Seg>
      {plan.contradictions > 0 && (
        <>
          <span className="text-muted-foreground">·</span>
          <Seg to="entities-section">{plural(plan.contradictions, "contradiction")}</Seg>
        </>
      )}
      <span className="text-muted-foreground">· pages regenerate on save</span>
    </div>
  );
}

function ReviewPanel(props: {
  plan: StagedPlan | undefined;
  loading: boolean;
  reanalyzing: boolean; committing: boolean;
  job: IngestJob | undefined;
  description: string; setDescription: (s: string) => void;
  excludedEntities: Set<string>; setExcludedEntities: (s: Set<string>) => void;
  excludedClaims: Set<string>; setExcludedClaims: (s: Set<string>) => void;
  instructions: string; setInstructions: (s: string) => void;
  mergeThreshold: number; setMergeThreshold: (n: number) => void;
  mergeOverrides: Map<string, string | null>;
  setMergeOverrides: (m: Map<string, string | null>) => void;
  onReanalyze: () => void; onApprove: () => void; onDiscard: () => void;
  approving: boolean; discarding: boolean; error: string | null;
}) {
  const { plan, loading } = props;

  const toggle = (set: Set<string>, key: string, apply: (s: Set<string>) => void) => {
    const next = new Set(set);
    next.has(key) ? next.delete(key) : next.add(key);
    apply(next);
  };

  // Is this entity currently set to merge (explicit override, else threshold default)?
  const isMerging = (e: StagedEntity): boolean => {
    if (props.mergeOverrides.has(e.name)) return props.mergeOverrides.get(e.name) !== null;
    const top = e.candidates[0];
    return !!top && top.confidence >= props.mergeThreshold;
  };
  const setEntityMerge = (e: StagedEntity, merge: boolean) => {
    const next = new Map(props.mergeOverrides);
    // store the explicit choice: target node id to merge, or null to keep separate
    next.set(e.name, merge && e.candidates[0] ? e.candidates[0].node_id : null);
    props.setMergeOverrides(next);
  };

  const merges = plan ? computeMerges(plan, props.mergeThreshold, props.mergeOverrides) : {};
  const mergeCount = Object.keys(merges).length;
  const hasCandidates = plan
    ? Object.values(plan.groups).flat().some((e) => e.candidates.length > 0)
    : false;

  const keptEntities = plan
    ? Object.values(plan.groups).flat().filter((e) => !props.excludedEntities.has(e.name)).length
    : 0;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Review — nothing saved yet</CardTitle>
      </CardHeader>
      <CardContent>
        <Stack size="m">
          <Alert>
            <Info />
            <AlertDescription>
              stoa analyzed this document. Expand the groups below to see exactly what it will add.
              Uncheck anything you don't want, optionally give revision instructions and re-analyze,
              then <b>Approve</b> to save. <b>Nothing is in your brain until you approve.</b>
            </AlertDescription>
          </Alert>

          {props.reanalyzing && (
            <IngestProgress kind="reanalyze" review job={props.job} />
          )}

          {plan && !loading && (
            <Stack size="m">
              <Field label="Description"
                description="A one-line summary of this source. Edit it before saving if you like.">
                <Input aria-label="Description" value={props.description}
                  onChange={(e) => props.setDescription(e.target.value)}
                  placeholder="One-line description" />
              </Field>

              {/* Read-only transparency: the genre stoa inferred. No edit control (correction
                  is a later feature); hidden when nothing meaningful was detected. */}
              {plan.genre && plan.genre !== "other" && (
                <p className="text-xs text-muted-foreground">Detected type: {plan.genre}</p>
              )}

              <ReviewSummary
                plan={plan} keptEntities={keptEntities} mergeCount={mergeCount}
                hasCandidates={hasCandidates}
              />

              {/* Resolve look-alikes: a dedicated, always-visible step. When new entities
                  resemble something already in the brain, high-confidence ones are pre-merged
                  (reversible) and the slider tunes how aggressive that is. When there are no
                  look-alikes, a calm all-clear makes clear resolution ran and needs no action. */}
              <div id="resolve-lookalikes" className="space-y-2 rounded-lg border border-dashed p-3">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                  <span className="text-sm font-medium">Resolve look-alikes</span>
                  {hasCandidates && (
                    /* Mobile: the slider group drops to its own full-width line (label above it),
                       and the slider grows to fill it — a fixed 140px slider + two labels crowded
                       the 360px row. `sm:` restores the desktop inline, right-aligned 140px slider. */
                    <div className="flex w-full items-center gap-2 sm:ml-auto sm:w-auto">
                      <span className="text-xs text-muted-foreground whitespace-nowrap">
                        Auto-merge above
                      </span>
                      <Slider
                        aria-label="Auto-merge confidence threshold"
                        className="flex-1 sm:w-[140px] sm:flex-none"
                        min={50} max={100} step={1}
                        value={[props.mergeThreshold]}
                        onValueChange={(v) => props.setMergeThreshold(v[0])}
                      />
                      <span className="w-9 text-xs font-medium tabular-nums">{`${props.mergeThreshold}%`}</span>
                    </div>
                  )}
                </div>
                {hasCandidates ? (
                  Object.values(plan.groups).flat()
                    .filter((e) => e.candidates.length > 0 && !props.excludedEntities.has(e.name))
                    .map((e) => (
                      <ResolveControl
                        key={e.name} entity={e} merging={isMerging(e)}
                        onSetMerge={(merge) => setEntityMerge(e, merge)}
                      />
                    ))
                ) : (
                  <div className="flex items-center gap-2 text-sm text-muted-foreground">
                    <CheckCircle2 className="size-4 text-success" aria-hidden />
                    <span>{allClearMessage(plan)}</span>
                  </div>
                )}
              </div>

              <Accordion id="entities-section" type="multiple">
                {Object.entries(plan.groups).map(([type, entities]) => (
                  <AccordionItem key={type} value={type} className="rounded-lg border px-4">
                    <AccordionTrigger>{`${type} (${entities.length})`}</AccordionTrigger>
                    <AccordionContent>
                      <Stack size="s">
                        {entities.map((e) => (
                          <EntityRow
                            key={e.name} entity={e}
                            entityExcluded={props.excludedEntities.has(e.name)}
                            claimExcluded={(t) => props.excludedClaims.has(t)}
                            onToggleEntity={() => toggle(props.excludedEntities, e.name, props.setExcludedEntities)}
                            onToggleClaim={(t) => toggle(props.excludedClaims, t, props.setExcludedClaims)}
                          />
                        ))}
                      </Stack>
                    </AccordionContent>
                  </AccordionItem>
                ))}
              </Accordion>

              {/* Honest, entity-free hints on what a revision instruction can do (no invented
                  companies, no "tell stoa how to do the analysis"). */}
              <Field label="Revision instructions (optional)"
                description="Not quite right? Tell stoa what to change, then re-analyze. For example: merge two names that are the same thing, skip a section, focus on decisions over logistics, or keep an entity separate.">
                <Textarea value={props.instructions} rows={2}
                  onChange={(e) => props.setInstructions(e.target.value)}
                  placeholder="e.g. “Treat the two spellings of the same team as one.”  or  “Ignore the scheduling details.”" />
              </Field>
              <Button variant="secondary" className="self-start" onClick={props.onReanalyze} disabled={!props.instructions.trim()}>
                Re-analyze with instructions
              </Button>
            </Stack>
          )}

          {props.committing && (
            <IngestProgress kind="commit" review job={props.job} />
          )}
          {props.error && <p className="text-sm text-destructive">{props.error}</p>}
          {/* Sticky save bar (design): stays in reach as you scroll a long review, backed by a
              gradient so content fades under it. Primary "Save N to your brain" + Discard to the right. */}
          {/* -mx-6/px-6 matches CardContent's fixed px-6, so the bar spans cleanly to the card
              edges at every width (the padding isn't responsive). Mobile: stack the two buttons
              full-width so both stay reachable on a 360px line; sm: restores the desktop row with
              Discard pushed right. */}
          <div className="sticky bottom-0 -mx-6 mt-1 flex flex-col items-stretch gap-2 bg-gradient-to-t from-card via-card/95 to-transparent px-6 pb-2 pt-4 sm:flex-row sm:items-center sm:gap-3">
            <Button disabled={loading || props.committing} onClick={props.onApprove}>
              {props.approving
                ? <Loader2 className="size-4 animate-spin" aria-hidden />
                : <CheckCircle2 className="size-4" aria-hidden />}
              Save{plan ? ` ${plural(keptEntities, "entity", "entities")}` : ""} to your brain
            </Button>
            {/* Discard is a destructive action: give it a clear, theme-appropriate danger
                treatment (warm terracotta-red, works in both themes) so it reads as present + risky,
                not a faint ghost. */}
            <Button variant="danger" className="sm:ml-auto" disabled={props.committing || props.reanalyzing}
              onClick={props.onDiscard}>
              {props.discarding
                ? <Loader2 className="size-4 animate-spin" aria-hidden />
                : <Trash2 className="size-4" aria-hidden />}
              Discard
            </Button>
          </div>
        </Stack>
      </CardContent>
    </Card>
  );
}

// Subtle, theme-appropriate tint for a merge-confidence percentage: high confidence reads in
// the success (emerald) accent, lower confidence stays muted. Text-only, not a loud badge.
// (The theme defines --success but no amber token, so we keep to those two.)
function confidenceClass(confidence: number): string {
  if (confidence >= 85) return "text-success";
  if (confidence >= 65) return "text-success/70";
  return "text-muted-foreground";
}

function ResolveControl(props: {
  entity: StagedEntity;
  merging: boolean;
  onSetMerge: (merge: boolean) => void;
}) {
  const top = props.entity.candidates[0];
  if (!top) return null;
  return (
    <div className="ml-6 mt-1 flex flex-wrap items-center gap-2 rounded-md bg-muted/40 px-2 py-1 text-sm">
      {/* Name the extracted entity being resolved, then the existing node it resembles, so the
          row reads "{new} · looks like {existing} {confidence}%" — clear what merges into what. */}
      <b>{props.entity.name}</b>
      <span className="text-muted-foreground">· looks like</span>
      <b>{top.name}</b>
      <span className={`font-medium tabular-nums ${confidenceClass(top.confidence)}`}>
        {`${top.confidence}%`}
      </span>
      <div className="ml-auto flex gap-1">
        <Button
          size="sm" variant={props.merging ? "default" : "outline"}
          className="h-6 px-2 text-xs"
          aria-pressed={props.merging}
          onClick={() => props.onSetMerge(true)}
        >
          Merge
        </Button>
        <Button
          size="sm" variant={!props.merging ? "default" : "outline"}
          className="h-6 px-2 text-xs"
          aria-pressed={!props.merging}
          onClick={() => props.onSetMerge(false)}
        >
          Keep separate
        </Button>
      </div>
    </div>
  );
}

function EntityRow(props: {
  entity: StagedEntity;
  entityExcluded: boolean;
  claimExcluded: (t: string) => boolean;
  onToggleEntity: () => void;
  onToggleClaim: (t: string) => void;
}) {
  const { entity } = props;
  return (
    <div>
      <label className="flex items-center gap-2">
        <Checkbox checked={!props.entityExcluded} onCheckedChange={props.onToggleEntity} />
        <span>
          <b>{entity.name}</b>{" "}
          {entity.is_new
            ? <Badge className="bg-success/15 text-success">new</Badge>
            : <Badge variant="secondary">update</Badge>}
        </span>
      </label>
      {entity.summary && <div className="pl-6 text-sm text-muted-foreground">{entity.summary}</div>}
      {!props.entityExcluded && (entity.relationships.length > 0 || entity.claims.length > 0) && (
        <div className="space-y-1 pl-6 pt-1">
          {entity.relationships.map((r) => (
            <div key={r} className="text-xs text-muted-foreground">↳ {r}</div>
          ))}
          {entity.claims.map((c) => (
            <label key={c} className="flex items-center gap-2">
              <Checkbox checked={!props.claimExcluded(c)} onCheckedChange={() => props.onToggleClaim(c)} />
              <span className="text-[0.85rem]">{c}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

