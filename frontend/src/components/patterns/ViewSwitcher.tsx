import { motion } from "motion/react";
import { springUnderline } from "@/lib/motion";
import { cn } from "@/lib/utils";

/**
 * The Library/Wiki view-switcher — a quiet segmented control with a spring-animated active
 * pill (a shared `layoutId` slides it between options). Ported from the design's
 * `.viewseg` / design `Segmented` — down to its 400/32 underline spring (`springUnderline`)
 * so the pill slides with the exact physics the design had. Use for Overview · Pages ·
 * Concepts · Graph. For a plain non-animated segmented control, shadcn's ToggleGroup (UI
 * section) is the base.
 */
export interface ViewOption<T extends string> {
  value: T;
  label: React.ReactNode;
}

export function ViewSwitcher<T extends string>({
  options,
  value,
  onChange,
  layoutId = "viewseg-active",
  className,
}: {
  options: ViewOption<T>[];
  value: T;
  onChange: (v: T) => void;
  layoutId?: string;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "inline-flex gap-0.5 rounded-[10px] border border-border bg-secondary p-[3px]",
        className,
      )}
      role="tablist"
    >
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(o.value)}
            className={cn(
              "relative inline-flex items-center gap-1.5 rounded-[7px] px-3.5 py-1.5 text-[12.5px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
              active ? "text-foreground" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {active && (
              <motion.span
                layoutId={layoutId}
                transition={springUnderline}
                className="absolute inset-0 rounded-[7px] border border-line-strong bg-card shadow-sm"
              />
            )}
            {/* inline-flex so an icon inside the label centers vertically with the text (a plain inline
                span let the SVG drop to the text baseline — the "icons not centered" bug). */}
            <span className="relative inline-flex items-center gap-1.5">{o.label}</span>
          </button>
        );
      })}
    </div>
  );
}
