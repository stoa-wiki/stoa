import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  ChevronRight, Clock, PlusCircle, CornerUpLeft, GitCommitHorizontal,
  FileText, Users, Lock, Sparkles, ArrowRight,
} from "lucide-react";
import { getConceptHistory } from "@/api/client";
import { listGrants } from "@/api/auth";
import { sourceRoute } from "@/lib/deeplink";
import { cn } from "@/lib/utils";
import type { HistoryEvent } from "@/api/types";

/**
 * The inline, COLLAPSED-BY-DEFAULT History strip that sits directly under the concept's
 * facts card. Reading stays calm: a single quiet toggle row until the user opens it. Expanded, it's
 * a timeline of how the concept's facts EVOLVED — one node per change, oldest link trailing to
 * newest at the top (the endpoint returns newest-first).
 *
 * HONEST TO THE DATA: the real `GET /brains/:id/concepts/:nodeId/history` endpoint emits only two
 * event kinds — `add` (a claim/relation was added → "Added") and `supersede` (a claim was retired →
 * "Updated"). The old mockup also drew `create`/`conflict`, but those never appear in real data, so
 * we don't invent them. An unknown kind (future-proofing) renders generically — never a crash.
 *
 * PER-PERSON ATTRIBUTION is a SHARED-brain affordance only. "Shared" means the brain has ≥1 grant
 * (there is no `visibility` field): we read `listGrants(brainId)` and treat `.length > 0` as shared.
 * A failed/empty grants lookup fails SAFE → not shared → no attribution shown (no "you" noise, no
 * badge). On a shared brain each event shows who introduced it (`added_by.name`, or "you" when the
 * stamp is null) plus a small "tracked per person" badge; on a solo/local brain that's all omitted.
 *
 * RESILIENCY: a failed history fetch degrades quietly — the strip simply doesn't render (returns
 * null), never a broken toggle or a bare error in the reading column. Same for an empty history.
 */

// The two kinds the backend actually emits. `add` → "Added" (a claim/relation appeared);
// `supersede` → "Updated" (a claim was retired/replaced). Anything else falls through to a generic
// treatment so a future kind can't crash the strip.
const KIND_META: Record<string, { word: string; icon: typeof PlusCircle; colorVar: string }> = {
  add: { word: "Added", icon: PlusCircle, colorVar: "var(--secondary-brand)" },
  supersede: { word: "Updated", icon: CornerUpLeft, colorVar: "var(--warn)" },
};
const GENERIC_META = { word: "Changed", icon: GitCommitHorizontal, colorVar: "var(--muted-foreground)" };

function metaFor(kind: string) {
  return KIND_META[kind] ?? GENERIC_META;
}

/** A calm relative "when" for a history event (ISO → "today"/"3d ago"/date). Null → "". */
function formatWhen(iso: string | null): string {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const days = Math.floor((Date.now() - then) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 7) return `${days}d ago`;
  if (days < 30) return `${Math.floor(days / 7)}w ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function TimelineRow({
  event, shared, brainId, isLast,
}: {
  event: HistoryEvent;
  shared: boolean;
  brainId: string;
  isLast: boolean;
}) {
  const navigate = useNavigate();
  const meta = metaFor(event.kind);
  const Icon = meta.icon;
  const when = formatWhen(event.at);
  // On a shared brain, a null stamp means the current viewer added it → "you".
  const who = event.added_by?.name ?? "you";
  const isMe = !event.added_by;

  return (
    <div className="relative flex gap-3 pb-3.5 last:pb-0">
      {/* the connector line down to the next node (not on the last row) */}
      {!isLast && (
        <span
          className="absolute left-[10px] top-[22px] bottom-0 w-px bg-border"
          aria-hidden
        />
      )}
      <span
        className="z-[1] grid size-[21px] shrink-0 place-items-center rounded-full border"
        style={{
          color: meta.colorVar,
          background: `color-mix(in oklab, ${meta.colorVar} 14%, var(--card))`,
          borderColor: `color-mix(in oklab, ${meta.colorVar} 30%, transparent)`,
        }}
        aria-hidden
      >
        <Icon className="size-3" />
      </span>
      <div className="min-w-0 flex-1 pt-px">
        <div className="text-[13px] leading-relaxed text-ink-soft">
          <span className="font-semibold" style={{ color: meta.colorVar }}>
            {meta.word}
          </span>{" "}
          {event.text}
        </div>
        {/* Supersede events name what REPLACED the retired fact (the superseded_by link made visible),
            so the timeline reads "old → replaced by new". Absent for adds / legacy rows → nothing shown. */}
        {event.superseded_by_text && (
          <div className="mt-0.5 flex items-start gap-1.5 text-[12px] leading-relaxed text-ink-faint">
            <ArrowRight className="mt-0.5 size-3 shrink-0" style={{ color: meta.colorVar }} aria-hidden />
            <span className="min-w-0">replaced by “{event.superseded_by_text}”</span>
          </div>
        )}
        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-ink-faint">
          {when && <span>{when}</span>}
          {when && event.source_id && <span className="opacity-50">·</span>}
          {event.source_id && (
            <button
              type="button"
              onClick={() => navigate(sourceRoute(brainId, event.source_id!))}
              className="inline-flex items-center gap-1 rounded-full border border-border bg-card px-2 py-0.5 text-[10.5px] text-muted-foreground transition-colors hover:border-secondary-brand hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
            >
              <FileText className="size-[11px] text-secondary-brand" aria-hidden />
              {event.source_title ?? "source"}
            </button>
          )}
          {shared && (
            <>
              <span className="opacity-50">·</span>
              <span
                className={cn(
                  "inline-flex items-center gap-1 font-semibold",
                  isMe ? "text-primary" : "text-muted-foreground",
                )}
              >
                {!isMe && <Users className="size-[11px] text-ink-faint" aria-hidden />}
                added by {who}
              </span>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

export function HistoryStrip({ brainId, nodeId }: { brainId: string; nodeId: string }) {
  const [open, setOpen] = useState(false);

  const historyQ = useQuery({
    queryKey: ["concept-history", brainId, nodeId],
    queryFn: () => getConceptHistory(brainId, nodeId),
    enabled: !!brainId && !!nodeId,
  });

  // "Shared" = the brain has ≥1 access grant. Fail-safe: a failed/empty lookup ⇒ NOT shared, so we
  // never leak "you"/per-person copy on a solo brain (and never show it if we simply can't tell).
  const grantsQ = useQuery({
    queryKey: ["grants", brainId],
    queryFn: () => listGrants(brainId),
    enabled: !!brainId,
    retry: false,
  });
  const shared = (grantsQ.data?.length ?? 0) > 0;

  const events = historyQ.data ?? [];

  // Degrade quietly: no history (or a failed fetch) → render nothing. The reading column stays calm.
  if (historyQ.isError || events.length === 0) return null;

  return (
    <div className="mb-7 overflow-hidden rounded-[var(--radius)] border border-border bg-surface-2/50">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 px-4 py-3 text-left text-[12.5px] font-semibold text-ink-soft transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/50"
      >
        <ChevronRight
          className={cn("size-4 shrink-0 text-ink-faint transition-transform", open && "rotate-90")}
          aria-hidden
        />
        <Clock className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
        <span className="tracking-[0.01em]">History</span>
        <span className="text-[11px] font-medium text-ink-faint">
          {events.length} change{events.length === 1 ? "" : "s"}
        </span>
        {shared && (
          <span className="ml-auto inline-flex items-center gap-1.5 rounded-full bg-secondary-brand-soft px-2.5 py-0.5 text-[10.5px] font-semibold text-secondary-brand">
            <Users className="size-[11px]" aria-hidden />
            tracked per person
          </span>
        )}
      </button>

      {open && (
        <div className="border-t border-border px-4 pb-4 pt-3.5">
          <div className="flex flex-col">
            {events.map((e, i) => (
              <TimelineRow
                key={`${e.at ?? "na"}-${e.source_id ?? "na"}-${i}`}
                event={e}
                shared={shared}
                brainId={brainId}
                isLast={i === events.length - 1}
              />
            ))}
          </div>
          <div className="mt-2 flex items-center gap-1.5 text-[11px] text-ink-faint">
            {shared ? (
              <>
                <Lock className="size-[11px] shrink-0 text-secondary-brand" aria-hidden />
                stoa keeps a persistent, per-person record of every change on a shared brain.
              </>
            ) : (
              <>
                <Sparkles className="size-[11px] shrink-0 text-secondary-brand" aria-hidden />
                Every change traces back to the document that introduced it.
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
