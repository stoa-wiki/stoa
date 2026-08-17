import { FileText, Layers, Link2, Network } from "lucide-react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { EntityDot, typeColorVar, typeLabel } from "@/components/patterns/EntityType";

/**
 * HoverPeek: the ONE universal hover/focus preview of the Wiki tab. Wrap any element (a
 * concept chip, a tree leaf, a "recently added" row) and, on hover or keyboard-focus, it reveals a
 * calm peek card — the thing's type + name + one-line summary + counts — WITHOUT navigating. A click
 * on the wrapped element still does whatever that element does (open the concept, open the source);
 * the peek is display-only, exactly the mockup's `showPeek()` behavior (the `.peek-card`).
 *
 * It is deliberately DUMB / presentational — it never fetches. Callers already hold the concept/
 * source data from their list queries and pass the minimal fields they have; whatever's absent
 * (a missing summary, unknown counts) is simply omitted, never a placeholder or a fetch. We reuse
 * the shadcn `Tooltip` primitive (the same one the CitationPeek uses) so the peek is hover- AND
 * keyboard-accessible, and opens/closes on its own — no click-to-pin, no interactive controls inside.
 *
 * Two shapes, one card:
 *   • a CONCEPT peek — type chip + name + summary + "N sources · N claims · N links";
 *   • a SOURCE peek — category + name + snippet + "N concepts · N claims".
 *
 * a11y note: Radix renders the tooltip content twice (a visible copy + a visually-hidden copy for
 * screen readers). We give `TooltipContent` an explicit `aria-label` (the item name) so the hidden
 * copy announces just the name rather than duplicating every body string — keeping the DOM's text
 * clean for both AT users and tests.
 */

/** The minimal facts a CONCEPT peek renders — the caller supplies whatever it has. */
export interface HoverPeekConcept {
  name: string;
  type: string;
  summary?: string | null;
  sourceCount?: number;
  claimCount?: number;
  linkCount?: number;
}

/** The minimal facts a SOURCE peek renders. */
export interface HoverPeekSource {
  title: string;
  category?: string | null;
  snippet?: string | null;
  conceptCount?: number;
  claimCount?: number;
}

/** "1 source" / "2 sources" — small inline pluralizer so the counts read naturally. */
function count(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

function ConceptPeekCard({ concept }: { concept: HoverPeekConcept }) {
  // Only render a counts row when the caller actually knows a count (chips often don't).
  const parts: React.ReactNode[] = [];
  if (concept.sourceCount != null)
    parts.push(
      <span key="s" className="inline-flex items-center gap-1">
        <FileText className="size-3 text-accent" aria-hidden /> {count(concept.sourceCount, "source")}
      </span>,
    );
  if (concept.claimCount != null)
    parts.push(
      <span key="c" className="inline-flex items-center gap-1">
        <Layers className="size-3 text-accent" aria-hidden /> {count(concept.claimCount, "claim")}
      </span>,
    );
  if (concept.linkCount != null)
    parts.push(
      <span key="l" className="inline-flex items-center gap-1">
        <Link2 className="size-3 text-accent" aria-hidden /> {count(concept.linkCount, "link")}
      </span>,
    );

  return (
    <>
      <div
        className="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10.5px] font-semibold"
        style={{
          color: typeColorVar(concept.type),
          background: `color-mix(in oklab, ${typeColorVar(concept.type)} 14%, transparent)`,
        }}
      >
        <EntityDot type={concept.type} />
        {typeLabel(concept.type)}
      </div>
      <div className="mt-1.5 text-[13px] font-semibold text-foreground">{concept.name}</div>
      {concept.summary && (
        <p className="mt-1 line-clamp-3 text-[12px] leading-relaxed text-ink-soft">{concept.summary}</p>
      )}
      {parts.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border pt-2 text-[10.5px] text-muted-foreground">
          {parts.map((p, i) => (
            <span key={i} className="inline-flex items-center gap-2">
              {i > 0 && <span className="opacity-50">·</span>}
              {p}
            </span>
          ))}
        </div>
      )}
    </>
  );
}

function SourcePeekCard({ source }: { source: HoverPeekSource }) {
  const parts: React.ReactNode[] = [];
  if (source.conceptCount != null)
    parts.push(
      <span key="c" className="inline-flex items-center gap-1">
        <Network className="size-3 text-accent" aria-hidden /> {count(source.conceptCount, "concept")}
      </span>,
    );
  if (source.claimCount != null)
    parts.push(
      <span key="cl" className="inline-flex items-center gap-1">
        <Layers className="size-3 text-accent" aria-hidden /> {count(source.claimCount, "claim")}
      </span>,
    );

  return (
    <>
      <div className="flex items-center gap-1.5 text-[10.5px] font-semibold text-muted-foreground">
        <FileText className="size-3 text-accent" aria-hidden />
        {source.category || "Source"}
      </div>
      <div className="mt-1.5 text-[13px] font-semibold text-foreground">{source.title}</div>
      {source.snippet && (
        <p className="mt-1 line-clamp-3 text-[12px] leading-relaxed text-ink-soft">{source.snippet}</p>
      )}
      {parts.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-border pt-2 text-[10.5px] text-muted-foreground">
          {parts.map((p, i) => (
            <span key={i} className="inline-flex items-center gap-2">
              {i > 0 && <span className="opacity-50">·</span>}
              {p}
            </span>
          ))}
        </div>
      )}
    </>
  );
}

/**
 * Wrap a single element in a hover/focus preview. Supply EITHER `concept` or `source`. The wrapped
 * child becomes the tooltip trigger (via `asChild`), so its own click/keyboard behavior is preserved.
 */
export function HoverPeek({
  concept,
  source,
  children,
}: {
  concept?: HoverPeekConcept;
  source?: HoverPeekSource;
  children: React.ReactNode;
}) {
  // Nothing to preview → render the child untouched (no empty tooltip, no wasted DOM).
  if (!concept && !source) return <>{children}</>;

  const ariaLabel = concept?.name ?? source?.title;

  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent
        side="top"
        align="start"
        aria-label={ariaLabel}
        // A calm surface card (not the default dark solid tooltip), matching CitationPeek's peek.
        className="w-64 max-w-[min(16rem,90vw)] border border-border bg-popover p-3 text-popover-foreground shadow-md [&_svg]:!fill-none"
        data-testid="hover-peek"
      >
        {concept ? <ConceptPeekCard concept={concept} /> : source ? <SourcePeekCard source={source} /> : null}
      </TooltipContent>
    </Tooltip>
  );
}
