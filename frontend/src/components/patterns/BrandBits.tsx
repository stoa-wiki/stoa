import { cn } from "@/lib/utils";

/**
 * The scarce verdigris "brand secondary" affordances, ported from the design's
 * `.chip-2` / `.btn-accent2` / `.overline` / `.overline-2`. Use these SPARINGLY — verdigris
 * is the antiquity differentiator, reserved for knowledge affordances (a second entity
 * family, links, the graph's alt node color), never as general chrome.
 */

/** A low-alpha verdigris pill — a knowledge affordance chip. */
export function BrandChip({ children, className }: { children: React.ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex h-[22px] items-center gap-1.5 rounded-full bg-secondary-brand-soft px-2.5 text-[11.5px] font-semibold text-secondary-brand",
        className,
      )}
    >
      {children}
    </span>
  );
}

/** The scarce verdigris CTA (secondary to the terracotta primary). */
export function BrandButton({
  children,
  className,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      className={cn(
        "inline-flex h-9 items-center gap-2 rounded-[var(--radius-sm)] bg-secondary-brand px-4 text-sm font-medium text-secondary-brand-foreground shadow-sm transition-colors hover:bg-secondary-brand-hover focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-50",
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}

/** Editorial section eyebrow. `tone="brand"` uses verdigris; default is terracotta. */
export function Overline({
  children,
  tone = "primary",
  className,
}: {
  children: React.ReactNode;
  tone?: "primary" | "brand";
  className?: string;
}) {
  return (
    <span
      className={cn(
        "text-[11.5px] font-semibold uppercase tracking-[0.14em]",
        tone === "brand" ? "text-secondary-brand" : "text-primary",
        className,
      )}
    >
      {children}
    </span>
  );
}
