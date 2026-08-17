import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, ChevronDown, FileText, Minus, Waypoints } from "lucide-react";
import type { RetrievalTrace, SourceProvenance, TraceStage } from "@/api/types";
import { stageMeta } from "./traceMeta";

// The model roles shown in the "Models used" line, in a stable display order. A role renders only
// when the backend supplied it (e.g. "rerank" is absent when no reranker was configured).
const MODEL_ROLES: { key: string; label: string }[] = [
  { key: "embed", label: "meaning search" },
  { key: "rerank", label: "re-ranker" },
  { key: "chat", label: "answer" },
];

/**
 * The "how stoa found this" panel, now rendered INLINE under the answer as an
 * expand/collapse (was a separate right-side drawer). Reproduces the design's HowDrawer feel —
 * a glanceable trigger chip, then the ordered stage cards (ran vs. skipped) — but IN the chat, and
 * shows the ACTUAL retrieved content the backend now returns (trace enrichment):
 *   • the traversed knowledge-graph CONCEPTS (real node names, type-dotted), and
 *   • the actual retrieved CHUNKS (the real passage text stoa read),
 * each labelled with its brain for multi-brain queries. No faked content — every card/chunk/concept
 * comes straight from `trace`; an affordance renders only when there's real data behind it.
 */
export function InlineTrace({
  trace,
  retrievalNote,
  sources,
}: {
  trace: RetrievalTrace | null;
  retrievalNote?: string;
  sources: SourceProvenance[];
}) {
  const [open, setOpen] = useState(false);
  const summary = buildSummary(trace, retrievalNote);
  // Nothing real to show → render no affordance at all (never a fake "coming soon" chip).
  if (!summary && !(trace && trace.stages.length > 0)) return null;

  const stages = trace?.stages ?? [];
  const chunks = trace?.chunks ?? [];
  const concepts = trace?.concepts ?? [];
  // Show per-brain labels only when the answer actually spanned >= 2 brains (keyed on the stable
  // brain_id) — single-brain stays clean.
  const brainIds = new Set(
    [...chunks, ...concepts].map((x) => x.brain_id).filter(Boolean) as string[],
  );
  const multiBrain = brainIds.size >= 2;
  const touched = trace?.context_source_ids ?? [];
  const titleById = new Map(sources.map((s) => [s.source_id, s.source_title]));
  // The models that actually derived the answer, shown in a stable role order (only roles present).
  const modelEntries = MODEL_ROLES.flatMap(({ key, label }) => {
    const id = trace?.models?.[key];
    return id ? [{ key, label, id }] : [];
  });

  return (
    <div className="mb-3">
      <button
        type="button"
        aria-expanded={open}
        data-testid="inline-trace-toggle"
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1.5 rounded-full border border-secondary-brand/25 bg-secondary-brand-soft px-3 py-1 text-xs font-medium text-secondary-brand transition-colors hover:brightness-105"
      >
        <Waypoints className="size-3.5" aria-hidden />
        See how stoa found this{summary ? ` — ${summary}` : ""}
        <ChevronDown
          className={"size-3.5 transition-transform " + (open ? "rotate-180" : "")}
          aria-hidden
        />
      </button>

      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            key="trace-body"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="overflow-hidden"
          >
            <div
              data-testid="inline-trace-body"
              className="mt-2.5 rounded-[14px] border border-border bg-card/60 p-3.5"
            >
              <p className="text-[12.5px] leading-relaxed text-ink-soft">
                You never have to think about this — it runs automatically. Here's the exact path it
                took, and what it actually read.
              </p>

              {retrievalNote && (
                <div className="mt-3 rounded-[10px] border border-secondary-brand/25 bg-secondary-brand-soft px-3 py-2 text-[12px] text-secondary-brand">
                  {retrievalNote}
                </div>
              )}

              {/* Models used — the actual embed / rerank / chat model ids that derived the answer.
                  Only rendered when the backend supplied them (absent gracefully otherwise). */}
              {modelEntries.length > 0 && (
                <div
                  data-testid="trace-models"
                  className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-muted-foreground"
                >
                  <span className="font-medium">Models used</span>
                  {modelEntries.map((m) => (
                    <span key={m.key} className="inline-flex items-center gap-1">
                      <span className="text-muted-foreground/70">{m.label}</span>
                      <span className="font-mono text-[11px] text-ink-soft">{m.id}</span>
                    </span>
                  ))}
                </div>
              )}

              {/* Ordered stages — ran vs. skipped, each with its plain-language "what it did". */}
              {stages.length > 0 && (
                <div className="mt-3 flex flex-col gap-2">
                  {stages.map((st, i) => {
                    const meta = stageMeta(st.name);
                    const Icon = meta.icon;
                    return (
                      <div
                        key={`${st.name}-${i}`}
                        className={
                          "rounded-[10px] border px-3 py-2 transition-colors " +
                          (st.ran
                            ? "border-border bg-card"
                            : "border-dashed border-border bg-card/40 opacity-70")
                        }
                      >
                        <div className="flex items-center gap-2.5">
                          <span
                            className={
                              "inline-flex size-6 shrink-0 items-center justify-center rounded-full " +
                              (st.ran
                                ? "bg-secondary-brand-soft text-secondary-brand"
                                : "bg-secondary text-muted-foreground")
                            }
                          >
                            <Icon className="size-3.5" aria-hidden />
                          </span>
                          <span className="flex-1 text-[13px] font-medium">{meta.label}</span>
                          {funnelText(st) && (
                            <span
                              data-testid={`trace-funnel-${st.name}`}
                              className="inline-flex items-center rounded-full bg-secondary px-2 py-0.5 font-mono text-[10.5px] tabular-nums text-ink-soft"
                            >
                              {funnelText(st)}
                            </span>
                          )}
                          <span
                            className={
                              "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10.5px] font-medium " +
                              (st.ran
                                ? "bg-secondary-brand-soft text-secondary-brand"
                                : "bg-secondary text-muted-foreground")
                            }
                          >
                            {st.ran ? <Check className="size-3" aria-hidden /> : <Minus className="size-3" aria-hidden />}
                            {st.ran ? "ran" : "skipped"}
                          </span>
                        </div>
                        {meta.blurb && (
                          <p className="mt-1.5 pl-[34px] text-[11.5px] leading-[1.5] text-muted-foreground">
                            {meta.blurb}
                          </p>
                        )}
                        {/* The backend's real per-stage detail (gate reason, reranker mode, PPR
                            nodes/layer, fail-open note) — promoted to a legible line, not buried. */}
                        {st.detail && (
                          <p
                            data-testid={`trace-detail-${st.name}`}
                            className="mt-1 pl-[34px] text-[11.5px] leading-[1.5] text-ink-soft"
                          >
                            {st.detail}
                          </p>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Traversed concepts — the REAL graph nodes the walk followed. */}
              {concepts.length > 0 && (
                <div className="mt-4">
                  <div className="key-label mb-2 text-secondary-brand">
                    Traversed {concepts.length} connected concept{concepts.length === 1 ? "" : "s"}
                    {trace && trace.graph_depth > 0
                      ? ` · walked ${trace.graph_depth} hop${trace.graph_depth === 1 ? "" : "s"}`
                      : ""}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {concepts.map((c, i) => (
                      <span
                        key={`${c.name}-${i}`}
                        className="inline-flex items-center gap-1.5 rounded-full border border-border bg-secondary px-2.5 py-1 text-[11.5px] text-ink-soft"
                      >
                        <span className="size-1.5 rounded-full bg-secondary-brand" aria-hidden />
                        {c.name}
                        {multiBrain && c.brain_name && (
                          <span className="text-muted-foreground/70">· {c.brain_name}</span>
                        )}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* The ACTUAL retrieved passages — the real chunk text stoa read. */}
              {chunks.length > 0 && (
                <div className="mt-4">
                  <div className="key-label mb-2">
                    Read {chunks.length} passage{chunks.length === 1 ? "" : "s"}
                  </div>
                  <div className="flex flex-col gap-2">
                    {chunks.map((c, i) => (
                      <div
                        key={`${c.source_title}-${i}`}
                        className="rounded-[10px] border border-border bg-card px-3 py-2"
                      >
                        <div className="mb-1 flex items-center gap-1.5 text-[11.5px] font-medium text-muted-foreground">
                          <FileText className="size-3.5 shrink-0" aria-hidden />
                          <span className="min-w-0 truncate">{c.source_title || "source"}</span>
                          {multiBrain && c.brain_name && (
                            <span className="text-muted-foreground/70">· {c.brain_name}</span>
                          )}
                          {scoreText(c.score) && (
                            <span
                              data-testid="trace-chunk-score"
                              title="relevance score"
                              className="ml-auto shrink-0 rounded-full bg-secondary px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-ink-soft"
                            >
                              {scoreText(c.score)}
                            </span>
                          )}
                        </div>
                        <p className="border-l-2 border-secondary-brand/40 pl-2.5 text-[12px] italic leading-[1.55] text-ink-soft">
                          {clip(c.text)}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* When the walk touched sources beyond the seed chunks, list them by title. */}
              {chunks.length === 0 && touched.length > 0 && (
                <div className="mt-4">
                  <div className="key-label mb-2 text-secondary-brand">
                    Touched {touched.length} source{touched.length === 1 ? "" : "s"}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {touched.map((sid) => (
                      <span
                        key={sid}
                        className="inline-flex items-center gap-1.5 rounded-full border border-border bg-secondary px-2.5 py-1 text-[11.5px] text-ink-soft"
                      >
                        {titleById.get(sid) || "source"}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

// Clip a long passage so a single chunk can't dominate the panel; keep it readable.
function clip(text: string, max = 320): string {
  const t = text.trim();
  return t.length > max ? t.slice(0, max).trimEnd() + "…" : t;
}

// The "N → M" funnel badge for a stage, only when the backend recorded both counts. Stages that
// merely count what they found (vector/lexical carry `selected` alone) don't get a funnel arrow —
// only a real candidates→kept narrowing (fuse/rerank) shows the "→".
function funnelText(st: TraceStage): string {
  const { candidates, selected } = st;
  if (candidates != null && selected != null) return `${candidates} → ${selected}`;
  return "";
}

// A compact relevance-score badge for a passage; absent when the backend didn't carry a score.
// Rounded to 3 significant places so tiny cosine distances and larger rerank scores both read cleanly.
function scoreText(score: number | null | undefined): string {
  if (score == null || Number.isNaN(score)) return "";
  return score.toPrecision(3).replace(/\.?0+$/, "");
}

/** The glanceable one-line summary, from the REAL trace (never canned) — so the trigger reads
 *  e.g. "2 sources, walked 1 hop, re-ranked". */
function buildSummary(trace: RetrievalTrace | null, retrievalNote?: string): string {
  if (trace && trace.stages.length > 0) {
    const ran = trace.stages.filter((s) => s.ran).map((s) => s.name);
    const parts: string[] = [];
    const touched = trace.context_source_ids.length;
    if (touched > 0) parts.push(`${touched} source${touched === 1 ? "" : "s"}`);
    if (ran.includes("graph_walk") && trace.graph_depth > 0) {
      parts.push(`walked ${trace.graph_depth} hop${trace.graph_depth === 1 ? "" : "s"}`);
    }
    if (ran.includes("rerank")) parts.push("re-ranked");
    return parts.join(", ");
  }
  return retrievalNote ?? "";
}
