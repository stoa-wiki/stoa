import { cn } from "@/lib/utils";

/**
 * Inline citation marker — the design's superscript terracotta `.cite-marker`
 * (styles.css:309-330). Drops inline in prose (an answer, a wiki page) to point at a
 * numbered source. When given `onSelect` it's a real focusable button that jumps to the
 * source (e.g. scroll the Sources block into view / open the deep-link); without it, it's a
 * plain inline chip (for rendered markdown where there's no click target). The terracotta
 * look lives in the `.cite-marker` CSS utility so it works even inside raw rendered markdown.
 */
export function CiteMarker({
  n,
  onSelect,
  className,
}: {
  n: number;
  onSelect?: (n: number) => void;
  className?: string;
}) {
  if (onSelect) {
    return (
      <button
        type="button"
        className={cn("cite-marker", className)}
        aria-label={`Jump to source ${n}`}
        onClick={() => onSelect(n)}
      >
        {n}
      </button>
    );
  }
  return (
    <span className={cn("cite-marker", className)} role="note" aria-label={`Source ${n}`}>
      {n}
    </span>
  );
}
