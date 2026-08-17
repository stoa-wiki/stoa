import { FileText, MessagesSquare, Wallet } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * The shared usage/cost meter — ONE presentational component authored in the OSS design layer and
 * imported inward by any consuming surface via the `@`→`oss/frontend/src` alias ("one meter, reused everywhere").
 * It renders the human truth (questions + documents this period) and, ONLY when a caller
 * hands it BOTH estimate ends, a LABELED guiding-$ range beneath.
 *
 * NEVER-LEAK (the load-bearing rule): the $ block renders IFF both `estimateUsdLow` AND `estimateUsdHigh`
 * are real numbers. A collaborator/never-leak view simply omits the $ props → no dollars, no $ sign, no
 * estimate testid. A HALF range (one end only) counts as absent — we never show a one-sided figure.
 *
 * `hedged` switches the framing for the count-only path, where the engine persists NO tokens so the
 * $ is a count-derived ROUGH GUESS (dashed border + "rough guess" caveat). A caller with token-precise
 * numbers leaves `hedged` off → the solid-border "guiding estimate" framing.
 *
 * Purely presentational — no data fetching, no host knowledge. Desktop-first with the `max-sm:` idiom:
 * the two count tiles sit side-by-side and stack to one column on mobile.
 */
export function UsageMeter({
  questions,
  documents,
  periodLabel,
  estimateUsdLow,
  estimateUsdHigh,
  estimateLabel,
  hedged = false,
  className,
}: {
  questions: number;
  documents: number;
  periodLabel: string;
  estimateUsdLow?: number;
  estimateUsdHigh?: number;
  estimateLabel?: string;
  hedged?: boolean;
  className?: string;
}) {
  // The never-leak gate: BOTH ends must be real numbers. A half-range (or absent props) → no $ block.
  const hasEstimate =
    typeof estimateUsdLow === "number" && typeof estimateUsdHigh === "number";

  return (
    <div
      data-testid="usage-meter"
      className={cn(
        "rounded-[var(--radius)] border bg-card p-4 shadow-sm",
        hedged ? "border-dashed border-border" : "border-border",
        className,
      )}
    >
      <div className="mb-3 flex items-center justify-between gap-2">
        <span className="key-label">Usage</span>
        <span className="text-xs text-muted-foreground">{periodLabel}</span>
      </div>

      {/* Two count tiles — side-by-side on desktop, stacked on mobile (the max-sm: idiom). */}
      <div className="grid grid-cols-2 gap-3 max-sm:grid-cols-1">
        <CountTile icon={MessagesSquare} label="Questions" value={questions} />
        <CountTile icon={FileText} label="Documents" value={documents} />
      </div>

      {hasEstimate && (
        <div
          data-testid="usage-estimate"
          className="mt-3 flex items-start gap-2 border-t border-border/60 pt-3"
        >
          <Wallet className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden />
          <div className="min-w-0 flex-1">
            <div className="text-sm font-semibold text-foreground">
              {formatUsd(estimateUsdLow!)}–{formatUsd(estimateUsdHigh!)}
              <span className="ml-1.5 text-xs font-normal text-muted-foreground">
                {hedged ? "(rough guess)" : "(guiding estimate)"}
              </span>
            </div>
            {estimateLabel && (
              <p className="mt-0.5 text-[11.5px] leading-relaxed text-muted-foreground">
                {estimateLabel}
              </p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function CountTile({
  icon: Icon,
  label,
  value,
}: {
  icon: typeof MessagesSquare;
  label: string;
  value: number;
}) {
  return (
    <div className="rounded-[var(--radius)] border border-border/60 bg-secondary/40 px-3.5 py-3">
      <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Icon className="size-3.5" aria-hidden />
        {label}
      </div>
      <div className="mt-1 font-display text-2xl text-foreground">{value.toLocaleString()}</div>
    </div>
  );
}

/** A two-decimal USD figure (e.g. 1.2 → "$1.20"). Presentational only — the caller owns rounding policy. */
function formatUsd(v: number): string {
  return `$${v.toFixed(2)}`;
}
