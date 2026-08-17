import { useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import {
  BookOpen, FileText, Loader2, Mail, PenTool, Sparkles, Upload, Users, Wand2,
} from "lucide-react";
import { listSources } from "@/api/client";
import { sourceRoute } from "@/lib/deeplink";
import type { SourceSummary } from "@/api/types";

/**
 * The Wiki tab's Sources sub-tab: the "loved" auto-organized browser. The brain's committed
 * sources (newest-first from the API) grouped into card SECTIONS by their friendly `category` (the
 * backend infers a genre → "Meetings & Transcripts", "Specs & Docs", …). No folders to maintain —
 * stoa reads each file and sorts it. Every card click-throughs to the source reader (the Denoised/Raw
 * SourceView). Resilient: its own loading / error / empty states, never a crash.
 *
 * Category order mirrors the backend's `_GENRE_CATEGORY` friendly labels (and the mockup's
 * CATEGORY_ORDER intent) so the reading order is stable and legible; unknown/long-tail categories
 * sort after, alphabetically, with "Other" always last.
 */

// The friendly category reading order — mirrors backend `_GENRE_CATEGORY` (routes/library.py). Any
// category not listed sorts after these A→Z; "Other" is pinned last so the catch-all never leads.
const CATEGORY_ORDER = [
  "Meetings & Transcripts", "Specs & Docs", "Design docs", "Articles & Notes",
  "Research & Articles", "Summaries", "Chats", "Reference", "Email",
];

// A quiet per-category icon (falls back to a generic file). Keyed by the friendly label.
const CATEGORY_ICON: Record<string, React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>> = {
  "Meetings & Transcripts": Users,
  "Specs & Docs": FileText,
  "Design docs": PenTool,
  "Articles & Notes": BookOpen,
  "Research & Articles": BookOpen,
  Email: Mail,
};

function categoryRank(cat: string): number {
  const i = CATEGORY_ORDER.indexOf(cat);
  if (i >= 0) return i;
  if (cat === "Other") return 999; // catch-all always last
  return 500; // long-tail: after the known order, before "Other"
}

export function SourcesBrowser({ brainId }: { brainId: string }) {
  const navigate = useNavigate();
  const { data, isLoading, isError } = useQuery({
    queryKey: ["sources", brainId],
    queryFn: () => listSources(brainId),
    enabled: !!brainId,
  });

  const sources = data ?? [];

  // Group by friendly category, preserving the API's newest-first order WITHIN each group; order the
  // groups by the friendly reading order (known categories first, then long-tail A→Z, "Other" last).
  const groups = useMemo(() => {
    const by = new Map<string, SourceSummary[]>();
    for (const s of sources) {
      const key = s.category || "Other";
      (by.get(key) ?? by.set(key, []).get(key)!).push(s);
    }
    return [...by.entries()].sort(([a], [b]) => categoryRank(a) - categoryRank(b) || a.localeCompare(b));
  }, [sources]);

  if (isLoading) {
    return (
      <div className="flex justify-center py-20" data-testid="wiki-sources">
        <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
      </div>
    );
  }

  if (isError) {
    return (
      <div data-testid="wiki-sources" className="rounded-[var(--radius)] border border-destructive/40 bg-destructive-soft p-6 text-center">
        <p className="text-sm text-destructive">Couldn't load this brain's sources. Refresh to try again.</p>
      </div>
    );
  }

  if (sources.length === 0) {
    return (
      <div data-testid="wiki-sources" className="mx-auto max-w-[520px] px-4 py-16 text-center">
        <span className="mx-auto mb-4 flex size-14 items-center justify-center rounded-full bg-primary-soft">
          <Upload className="size-7 text-primary" aria-hidden />
        </span>
        <h2 className="font-display text-[22px]">No sources yet.</h2>
        <p className="mx-auto mt-2 max-w-[420px] text-[14px] leading-[1.6] text-muted-foreground">
          Drop in a document — a PDF, a meeting transcript, an email thread — and it shows up here,
          auto-sorted by what it actually is. No folders to maintain.
        </p>
        <button
          type="button"
          onClick={() => navigate(`/brains/${brainId}?tab=ingest`)}
          className="mt-6 inline-flex items-center gap-2 rounded-[12px] bg-primary px-5 py-2.5 text-[14px] font-medium text-primary-foreground shadow-sm transition-opacity hover:opacity-90"
        >
          <Upload className="size-4" aria-hidden />
          Drop in your first document
        </button>
      </div>
    );
  }

  return (
    <div data-testid="wiki-sources">
      {/* The "auto-organized" intro — the invisible mechanic made legible, calmly. */}
      <div className="mb-5 flex items-start gap-2.5">
        <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-primary-soft px-2.5 py-1 text-[12px] font-medium text-primary">
          <Wand2 className="size-3.5" aria-hidden /> Auto-organized
        </span>
        <span className="text-[13px] leading-[1.5] text-muted-foreground">
          Your documents, grouped by what they actually are — stoa reads each file and sorts it. No
          folders to maintain. Open any source for the cleaned text, or the raw original.
        </span>
      </div>

      <div className="flex flex-col gap-8">
        {groups.map(([category, docs]) => {
          const Icon = CATEGORY_ICON[category] ?? FileText;
          return (
            <section key={category}>
              {/* Mobile: `flex-wrap` so a long category title + count + the "categorized
                  automatically" tag wrap cleanly instead of crowding/overflowing at 360px. The icon
                  + title + count stay together on the first line (title truncates if very long); the
                  tag drops to its own line, still right-aligned via `ml-auto`. Desktop is unchanged —
                  everything fits on one row at ≥sm. */}
              <div className="mb-3 flex flex-wrap items-center gap-x-2.5 gap-y-1">
                <span className="inline-flex size-7 shrink-0 items-center justify-center rounded-[8px] bg-secondary text-muted-foreground">
                  <Icon className="size-4" aria-hidden />
                </span>
                <span className="min-w-0 truncate text-[15px] font-medium">{category}</span>
                <span className="shrink-0 text-[12.5px] text-muted-foreground">
                  {docs.length} document{docs.length === 1 ? "" : "s"}
                </span>
                <span className="ml-auto inline-flex shrink-0 items-center gap-1 text-[11.5px] text-muted-foreground">
                  <Sparkles className="size-3" aria-hidden /> categorized automatically
                </span>
              </div>
              <div className="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-3.5">
                {docs.map((s, i) => (
                  <SourceCard
                    key={s.id}
                    source={s}
                    delay={i * 0.03}
                    onOpen={() => navigate(sourceRoute(brainId, s.id))}
                  />
                ))}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
}

/** One source in the browser: kind + title + snippet + concept/claim counts · when · who added it. */
function SourceCard({
  source, delay, onOpen,
}: {
  source: SourceSummary;
  delay: number;
  onOpen: () => void;
}) {
  const who = source.added_by?.name;
  return (
    <motion.button
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.22, delay }}
      whileHover={{ y: -3 }}
      onClick={onOpen}
      aria-label={`Open ${source.title}`}
      className="edge-highlight flex min-h-[140px] flex-col gap-2 rounded-[var(--radius)] border border-border bg-card p-4 text-left shadow-sm transition-colors hover:border-primary/30"
    >
      <div className="flex items-start gap-2.5">
        <FileText className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
        <span className="min-w-0 flex-1 truncate text-[14px] font-medium">{source.title}</span>
      </div>
      {source.snippet && (
        <p className="line-clamp-2 flex-1 text-[12.5px] leading-[1.5] text-muted-foreground">
          {source.snippet}
        </p>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] text-muted-foreground">
        <span>
          {source.concept_count} concept{source.concept_count === 1 ? "" : "s"} ·{" "}
          {source.claim_count} claim{source.claim_count === 1 ? "" : "s"}
        </span>
        <span className="ml-auto flex items-center gap-2">
          {source.added_at && <span>{formatWhen(source.added_at)}</span>}
          <span>{who ? `added by ${who}` : "added by you"}</span>
        </span>
      </div>
    </motion.button>
  );
}

/** A calm relative "when" (ISO timestamp → "today"/"3d ago"/date) — mirrors KnowledgeLanding. */
function formatWhen(iso: string): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const days = Math.floor((Date.now() - then) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 7) return `${days}d ago`;
  if (days < 30) return `${Math.floor(days / 7)}w ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
