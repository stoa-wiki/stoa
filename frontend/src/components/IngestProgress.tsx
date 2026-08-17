import { motion } from "motion/react";
import { Check, Loader2 } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { Stack } from "@/components/primitives/Stack";
import { listItem, listContainer } from "@/lib/motion";
import { modelFromDetail, stageLabel, stagesFor } from "../api/stages";
import type { IngestJob } from "../api/types";

/** Stage-by-stage progress for a running ingest/commit/reanalyze job. Renders the ordered
 *  stage checklist (done / in-progress / pending) plus an overall bar; when the current
 *  stage reports a sub-count (step_n > 0) the bar reflects within-stage progress.
 *
 *  The analyzing UI is polished toward the design's AnalyzingView feel: each
 *  stage is a CARD with a circular status glyph (check / spinner / dot), the ACTIVE stage lifts
 *  (accent border + wash) and carries a "working…" chip, past stages read done, future stages dim.
 *  The honest detail is preserved — the real stage labels + the active stage's model id (in
 *  brackets) + the sub-count in the detail line — this is a styling elevation, not a downgrade.
 *
 *  `bare` drops the surrounding Card + "Working…" header so it can nest inside another
 *  container (e.g. an activity-panel row) without a card-in-card look. */
export function IngestProgress(props: {
  kind: "analyze" | "commit" | "reanalyze";
  review: boolean;
  job: IngestJob | undefined;
  bare?: boolean;
}) {
  const { job } = props;
  const stages = stagesFor(props.kind, props.review);
  // Before the first poll returns (job undefined) treat the job as just-started.
  const currentStage = job?.stage ?? "";
  const currentIndex = stages.indexOf(currentStage);

  // Overall percent: completed whole stages + fractional progress within the current one.
  const stageFraction = job && job.step_n > 0 ? job.step_i / job.step_n : 0;
  const done = currentIndex < 0 ? 0 : currentIndex;
  const overall = Math.min(
    100,
    Math.round(((done + stageFraction) / stages.length) * 100),
  );

  // Model id for the active stage (if it's a model-backed stage), shown in [brackets]
  // next to that stage's label.
  const activeModel = modelFromDetail(job?.detail ?? "");
  // A within-stage sub-count ("2/5") when the active stage reports one — honest detail retained.
  const subCount = job && job.step_n > 0 ? `${job.step_i}/${job.step_n}` : "";

  const body = (
    <Stack size="s">
      <div className="space-y-1">
        <div className="text-xs text-muted-foreground">Overall progress</div>
        <Progress value={overall} />
      </div>
      <motion.div variants={listContainer} initial="hidden" animate="show" className="space-y-1.5">
        {stages.map((id, i) => {
          // A stage is complete once we've moved past it; the current one is in progress.
          // While the job hasn't reported a stage yet, show the first as in-progress.
          const idx = currentIndex < 0 ? 0 : currentIndex;
          const isDone = i < idx;
          const isActive = i === idx;
          const label = stageLabel(id);
          return (
            <motion.div
              key={id}
              variants={listItem}
              className={
                "flex items-center gap-2.5 rounded-[10px] border px-2.5 py-2 transition-colors " +
                (isActive
                  ? "border-primary/40 bg-primary-soft/50"
                  : isDone
                    ? "border-border bg-card"
                    : "border-border/60 bg-card/40 opacity-60")
              }
            >
              <span
                className={
                  "grid size-[22px] shrink-0 place-items-center rounded-full " +
                  (isDone
                    ? "bg-success/15 text-success"
                    : isActive
                      ? "bg-primary-soft text-primary"
                      : "bg-secondary text-muted-foreground")
                }
              >
                {isDone ? (
                  <Check className="size-3.5" aria-hidden />
                ) : isActive ? (
                  <Loader2 className="size-3.5 animate-spin" aria-hidden />
                ) : (
                  <span className="size-1.5 rounded-full bg-current" aria-hidden />
                )}
              </span>
              <span className="min-w-0 flex-1">
                <span className={"block text-[13px] " + (isActive || isDone ? "font-medium text-foreground" : "text-muted-foreground")}>
                  {label}
                </span>
                {isActive && activeModel && (
                  <span className="block truncate text-[11px] text-muted-foreground">[{activeModel}]</span>
                )}
              </span>
              {isActive && (
                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-primary-soft px-2 py-0.5 text-[10.5px] font-medium text-primary">
                  {subCount || "working…"}
                </span>
              )}
            </motion.div>
          );
        })}
      </motion.div>
    </Stack>
  );

  if (props.bare) return body;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm text-muted-foreground">Working…</CardTitle>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}
