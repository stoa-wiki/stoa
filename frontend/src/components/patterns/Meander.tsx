import { cn } from "@/lib/utils";

/**
 * The meander (Greek-key) motif — an antiquity texture used SPARINGLY (hero / section
 * dividers only, never chrome). Verdigris, low opacity, per the design decision. A repeating
 * key pattern drawn as a single stroked path. Ported verbatim from the design's
 * `Meander.tsx` (the `.meander` CSS utility carries the verdigris color + opacity — see
 * index.css). One key unit is 18px wide; the pattern tiles across the requested width.
 */
export function Meander({
  width = 200,
  height = 16,
  className,
}: {
  width?: number;
  height?: number;
  className?: string;
}) {
  const unit = 18;
  const count = Math.max(1, Math.floor(width / unit));
  const paths = Array.from(
    { length: count },
    (_, i) => `M${2 + i * unit} 12 V4 H${12 + i * unit} V10 H${8 + i * unit}`,
  ).join(" ");
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${count * unit} 14`}
      fill="none"
      className={cn("meander", className)}
      aria-hidden
      preserveAspectRatio="xMidYMid meet"
    >
      <path d={paths} stroke="currentColor" strokeWidth={1.4} />
    </svg>
  );
}
