import { cn } from "@/lib/utils";

/**
 * Retrieval-transparency trace node — the "how stoa found this" live path cue, ported from
 * the design's `.trace-node` / `.trace-node-hit`. A `hit` node (a source that actually
 * grounded the answer) glows verdigris; a plain node is a traversed-but-not-cited step.
 * The animated connecting edge uses the `.trace-edge` keyframe (see index.css). Powers the
 * provenance UI.
 */
export function TraceNode({
  children,
  hit = false,
  className,
}: {
  children: React.ReactNode;
  hit?: boolean;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-medium",
        hit
          ? "border-secondary-brand/40 bg-secondary-brand-soft text-secondary-brand"
          : "border-border bg-secondary text-ink-soft",
        className,
      )}
    >
      {children}
    </span>
  );
}

/** A row of trace nodes with connecting arrows — the retrieval path at a glance. */
export function TraceLine({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-wrap items-center gap-2.5 text-[13px]">{children}</div>;
}
