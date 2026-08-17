import { Check, ChevronRight, ShieldCheck } from "lucide-react";
import { MCP_TOOL_SURFACE } from "./generated/tool-surface";

// Presentational bits for the Connect page.
// The `StepRail`, `ToolSurface`, and write-safety promise components,
// built on stoa's shadcn/Tailwind tokens (both themes). Kept in
// one module so the wizard, the "Other" card, and the dialog share the exact same chrome.

/**
 * A quiet 3-beat progress rail so the wizard never feels like a dead end:
 * Choose app → How it connects → Copy & connect. The middle beat is DROPPED when the chosen client
 * needs no transport question (public-only or single-path) — matching the wizard's real step count.
 * Past beats show a check; the current beat is highlighted terracotta; future beats sit muted.
 */
export function StepRail({ step, needsTransport }: { step: number; needsTransport: boolean }) {
  const beats = [
    { n: 1, label: "Choose app" },
    { n: 2, label: "How it connects", skip: !needsTransport },
    { n: 3, label: "Copy & connect" },
  ].filter((b) => !b.skip);

  return (
    <div
      data-testid="connect-step-rail"
      className="mb-6 flex flex-wrap items-center justify-center gap-2"
    >
      {beats.map((b, i) => {
        const active = step === b.n;
        const done = step > b.n;
        return (
          <div key={b.n} className="flex items-center gap-2">
            <div
              className={`flex items-center gap-2 ${
                active ? "text-foreground" : done ? "text-secondary-brand" : "text-muted-foreground"
              }`}
            >
              <span
                className={`grid size-[22px] shrink-0 place-items-center rounded-full border text-[11px] font-bold ${
                  done
                    ? "border-transparent bg-secondary-brand-soft text-secondary-brand"
                    : active
                      ? "border-primary/40 bg-primary-soft text-primary"
                      : "border-transparent bg-secondary text-ink-faint"
                }`}
              >
                {done ? <Check data-testid="beat-done" className="size-3" aria-hidden /> : b.n}
              </span>
              <span className="text-[12.5px] font-medium">{b.label}</span>
            </div>
            {i < beats.length - 1 && <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />}
          </div>
        );
      })}
    </div>
  );
}

/**
 * The 5-tool MCP surface as a clean aligned table — a fixed mono name
 * column + a wrapping summary column, so the block reads as a tidy table, not a ragged run-on. The
 * data is DERIVED from the live manifest (generated/tool-surface.ts), never hand-maintained — a
 * hardcoded copy could drift from the real tool surface. The
 * write tool carries a small verdigris "write" tag so the one tool that can change a brain is visible.
 */
export function ToolSurface() {
  return (
    <div className="flex flex-col">
      {MCP_TOOL_SURFACE.map((t) => (
        <div
          key={t.name}
          className="grid grid-cols-[132px_1fr] items-baseline gap-3 border-t border-border py-1.5 first:border-t-0"
        >
          <span className="whitespace-nowrap font-mono text-[12.5px] text-secondary-brand">{t.name}</span>
          <span className="text-[12.5px] leading-snug text-muted-foreground">
            {t.summary}
            {!t.readOnly && (
              <span className="ml-1.5 rounded bg-warn-soft px-1.5 py-px align-[1px] text-[10px] font-semibold uppercase tracking-wide text-warn">
                write
              </span>
            )}
          </span>
        </div>
      ))}
    </div>
  );
}

/**
 * The deliberate "Read-only by default" promise (a calm verdigris write-safety panel) —
 * stoa's standing safety story: a connected app can only READ a brain; writing (adding documents)
 * stays off until the owner turns it on, per brain, in that brain's settings. Not fine print — a
 * prominent panel, because it's the user's knowledge.
 */
export function WriteSafetyNote({ clientName }: { clientName?: string }) {
  const who = clientName ? `${clientName} can` : "Connected apps can";
  return (
    <div className="flex gap-3 rounded-xl border border-secondary-brand/25 bg-secondary-brand-soft p-3.5">
      <span className="grid size-[34px] shrink-0 place-items-center rounded-[10px] bg-card text-secondary-brand">
        <ShieldCheck className="size-[18px]" aria-hidden />
      </span>
      <div className="text-[12.5px] leading-relaxed text-ink-soft">
        <strong className="text-foreground">Read-only by default.</strong> {who} only <b>read</b> your
        brain. Writing — adding documents — stays off until you turn it on, <b>per brain</b>, in that
        brain's settings. Because it's your knowledge.
      </div>
    </div>
  );
}
