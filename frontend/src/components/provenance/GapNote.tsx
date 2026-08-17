import { AlertTriangle } from "lucide-react";

/**
 * The gap-note. When the graph detects the answer touches stale / thin / conflicting coverage,
 * the backend attaches a confident-only note (on by default; "" when there's nothing to flag). We
 * surface it inline under the answer as an on-brand honesty signal — stoa tells you when it's unsure,
 * which a flat-RAG chatbot can't. Renders nothing when there's no note (never a fabricated warning).
 */
export function GapNote({ note }: { note?: string }) {
  if (!note) return null;
  return (
    <div className="mt-3.5 flex gap-2.5 rounded-[10px] border border-transparent bg-warn-soft px-3 py-2.5">
      <AlertTriangle className="mt-0.5 size-[15px] shrink-0 text-warn" aria-hidden />
      <p className="text-[12.5px] leading-[1.5] text-ink-soft">{note}</p>
    </div>
  );
}
