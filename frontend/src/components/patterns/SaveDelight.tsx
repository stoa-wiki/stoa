import { Check } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * Save-delight — the ingest "it's in your brain" celebration, ported from the design's
 * `.pop-in` + `.ring-out` CSS motifs. A verdigris checkmark pops in while an expanding ring
 * radiates out. CSS-only, honors reduced-motion (index.css guard). Fire it on a successful
 * save; `key`-remount to replay.
 */
export function SaveDelight({ size = 64, className }: { size?: number; className?: string }) {
  return (
    <span
      className={cn("relative inline-grid place-items-center", className)}
      style={{ width: size, height: size }}
      role="img"
      aria-label="Saved to your brain"
    >
      <span
        className="pop-in absolute inset-0 grid place-items-center rounded-full bg-secondary-brand text-secondary-brand-foreground"
        style={{ fontWeight: 700 }}
      >
        <Check className="size-1/2" aria-hidden />
      </span>
      <span className="ring-out absolute inset-0 rounded-full border-2 border-secondary-brand" />
    </span>
  );
}
