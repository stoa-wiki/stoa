import { cn } from "@/lib/utils";

/**
 * The stoa mark — a stylized colonnade (the Stoa = a covered walkway of columns where the Stoics
 * taught). Three columns under a lintel: knowledge, held up and connected. Ported verbatim from the
 * design's `Brand.tsx`; SVG so it's crisp at any size and picks up the terracotta `--primary`.
 */
export function Mark({ size = 26, className }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden className={className}>
      <rect x="4" y="6" width="24" height="3.6" rx="1.6" fill="var(--primary)" />
      <rect x="6.6" y="11" width="3.4" height="13.5" rx="1.4" fill="var(--primary)" opacity="0.92" />
      <rect x="14.3" y="11" width="3.4" height="13.5" rx="1.4" fill="var(--primary)" opacity="0.92" />
      <rect x="22" y="11" width="3.4" height="13.5" rx="1.4" fill="var(--primary)" opacity="0.92" />
      <rect x="4" y="25.4" width="24" height="3.2" rx="1.6" fill="var(--primary)" />
    </svg>
  );
}

/** The mark + the "stoa" serif wordmark, side by side. Used in the top bar (→ home). */
export function Wordmark({ size = 22, className }: { size?: number; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2", className)}>
      <Mark size={size} />
      <span className="font-display" style={{ fontSize: size * 0.82, letterSpacing: "-0.02em" }}>
        stoa
      </span>
    </span>
  );
}
