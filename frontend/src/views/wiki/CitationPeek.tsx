import { useNavigate } from "react-router-dom";
import { FileText, CornerDownRight, Sparkles } from "lucide-react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { sourceRoute } from "@/lib/deeplink";
import type { KeyClaim } from "@/api/types";

/**
 * The inline claim-citation marker: the "cite" pill that follows every key claim on a
 * concept's facts card, and the evidence peek it reveals. This is the trust primitive of stoa's
 * auto-generated wiki — every synthesized claim traces back to the exact document (and, when the
 * backend supplies it, the exact passage) it was drawn from.
 *
 * Interaction (matches the mockup's `citeMarker` + `showCite`): the marker is a real, navigable
 * button — clicking (or Enter/Space) opens the source deep-link (`sourceRoute`). Hovering or
 * keyboard-focusing it reveals a small evidence peek showing:
 *   • the source title (ALWAYS), and
 *   • the exact passage the claim was extracted from — only when present. The backend reserves
 *     `passage` as nullable, so a null passage shows a calm fallback line, never a crash.
 *
 * We use a **Tooltip** (hover/focus peek) rather than a click-to-pin Popover for two reasons: it
 * reproduces the mockup's exact interaction (hover = see the evidence, click = open the source, one
 * click), and the peek is display-only text (source title + passage) with no interactive controls of
 * its own — which is precisely what a tooltip is for. Radix's Tooltip also opens on keyboard focus,
 * so the evidence isn't mouse-only, while the marker stays a genuine button so touch/keyboard users
 * still reach the source. When a claim has no known source we render no marker (nothing to cite).
 */
export function CitationPeek({ brainId, claim }: { brainId: string; claim: KeyClaim }) {
  const navigate = useNavigate();
  // Strip a trailing file extension for a calmer label (Spec.pdf → Spec), like the mockup.
  const shortTitle = (claim.source_title ?? "").replace(/\.(pdf|txt|md|eml|docx?|pptx?|csv|json)$/i, "");
  const canOpen = !!claim.source_id;
  // The exact verbatim quote the claim was drawn from. `source_quote` is the real span;
  // `passage` is the pre-quote placeholder — prefer the quote, fall back so nothing regresses.
  const quote = claim.source_quote ?? claim.passage;
  // Deep-link straight to the exact passage (#passage-{ordinal}) when stoa located the chunk;
  // otherwise open the source itself.
  const openSource = () => {
    if (claim.source_id) {
      navigate(sourceRoute(brainId, claim.source_id, claim.passage_ordinal ?? undefined));
    }
  };

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={
            claim.source_title
              ? `Citation — ${claim.source_title}${canOpen ? " (open source)" : ""}`
              : "Citation source"
          }
          title={claim.source_title ?? "source"}
          onClick={openSource}
          // Read clearly as a citation affordance. The old marker sat on the
          // neutral `--accent` (a near-white in light mode → the "too subtle" complaint). It now uses
          // the app's real citation colour, terracotta `--primary` (the same hue the `.cite-marker`
          // utility + CiteMarker use), NAMES its source (doc-icon + short source title) instead of the
          // opaque word "cite", and is a touch bigger/higher-contrast — still compact + inline after
          // the claim. Same button + hover-peek behaviour.
          className="ml-1.5 inline-flex h-[19px] max-w-[13rem] translate-y-px items-center gap-1 rounded-full border border-primary/45 bg-primary-soft px-2 align-middle text-[10.5px] font-semibold text-primary transition-colors hover:border-primary hover:bg-primary hover:text-primary-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        >
          <FileText className="size-2.5 shrink-0" aria-hidden />
          <span className="truncate">{shortTitle || "source"}</span>
        </button>
      </TooltipTrigger>
      <TooltipContent
        side="top"
        align="start"
        // Override the default dark solid tooltip with a calm evidence card on the surface tokens.
        className="w-80 max-w-[min(20rem,90vw)] border border-border bg-popover p-3.5 text-popover-foreground shadow-md [&_svg]:!fill-none"
        data-testid="citation-peek"
      >
        <div className="flex items-center gap-1.5 text-xs font-semibold text-accent">
          <FileText className="size-3 shrink-0" aria-hidden />
          <span className="min-w-0 truncate">{shortTitle || "Source"}</span>
          {canOpen && (
            <span className="ml-auto shrink-0 text-[10px] font-medium text-muted-foreground">
              click to open →
            </span>
          )}
        </div>
        <div className="mt-2 flex gap-2 text-[12.5px] leading-relaxed">
          <CornerDownRight className="mt-0.5 size-3 shrink-0 text-accent" aria-hidden />
          {quote ? (
            <span className="italic text-ink-soft">&ldquo;{quote}&rdquo;</span>
          ) : (
            <span className="text-muted-foreground">
              This claim traces to {shortTitle || "this source"}.
            </span>
          )}
        </div>
        <div className="mt-2.5 flex items-center gap-1.5 border-t border-border pt-2 text-[10px] text-muted-foreground">
          <Sparkles className="size-2.5 text-accent" aria-hidden />
          {quote
            ? "the exact passage stoa drew this claim from"
            : "the source stoa drew this claim from"}
        </div>
      </TooltipContent>
    </Tooltip>
  );
}
