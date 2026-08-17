import { useState } from "react";
import { ChevronDown, PanelLeft } from "lucide-react";
import { cn } from "@/lib/utils";
import { TreePane } from "./TreePane";
import { Breadcrumbs } from "./Breadcrumbs";
import { ConceptView } from "./ConceptView";
import { ConnectionsDrawer } from "./ConnectionsDrawer";

/**
 * The reading WORKSPACE shell, shown when a specific concept is open in the Wiki tab
 * (`/brains/:id/wiki/concepts/:conceptId`). It's the mockup's `.wux-shell` three-zone reading room:
 *
 *   ┌───────────┬──────────────────────────────┬──────────────┐
 *   │ TreePane  │  Breadcrumbs                  │ Connections  │
 *   │ (left     │  ──────────────────────────── │ drawer slot  │
 *   │  foldered │  ConceptView (cited article)  │ (placeholder)│
 *   │  tree)    │                               │              │
 *   └───────────┴──────────────────────────────┴──────────────┘
 *
 * The shell wires together the tree + the breadcrumbs, the reading pane with the real
 * ConceptView — the structured-facts card, claim-level citations, the synthesized prose, built-from,
 * and the metadata footer — and the right column with the ConnectionsDrawer — COLLAPSED BY
 * DEFAULT (a slim vertical "Connections" handle on the right edge), it opens an additive panel with a
 * local-graph peek + a 1/2/3-hop depth stepper and the relation-labeled "Linked from · with context"
 * backlinks. Opening it never hides the tree or the reading pane. (Related concepts are NOT here —
 * they live inline in the ConceptView facts card.) On a narrow viewport the three columns collapse to
 * one (the tree moves above the reading column), matching the mockup's `@media (max-width: 900px)`.
 */
export function WikiWorkspace({ brainId, conceptId }: { brainId: string; conceptId: string }) {
  // Mobile: the tree is a COLLAPSED disclosure (default closed) so the article — what you came
  // to read — is the first thing on screen, not a long full-width tree pushing it down. At `lg+` the
  // tree is the always-visible left column (this state is inert there; the toggle is `lg:hidden`).
  const [treeOpen, setTreeOpen] = useState(false);
  return (
    // `min-h` uses dvh (not vh) so the reading card tracks the CURRENT visible viewport on a phone
    // (URL-bar retract / keyboard), matching the earlier shell; on desktop dvh === vh (identical).
    // `content-start` below lg: with the tree collapsed there are TWO stacked mobile rows (browse bar
    // + article), and grid's default stretch would split the min-height between them — bloating the
    // slim browse bar into a tall dead band. Start-aligning keeps rows content-sized (article right
    // under the bar). `lg:content-normal` restores the default so the desktop columns fill the height.
    <div className="grid min-h-[calc(100dvh-160px)] grid-cols-1 content-start overflow-hidden rounded-[var(--radius)] border border-border bg-card lg:grid-cols-[280px_minmax(0,1fr)] lg:content-normal">
      {/* Left rail — the foldered, auto-revealing tree. Mobile: a collapsed "Browse this brain"
          disclosure above the article; desktop (lg+): the always-shown left column. */}
      <div className="flex min-h-0 min-w-0 flex-col lg:h-full">
        <button
          type="button"
          onClick={() => setTreeOpen((v) => !v)}
          aria-expanded={treeOpen}
          className="flex items-center gap-2 border-b border-border bg-secondary/40 px-4 py-3 text-[13.5px] font-medium text-muted-foreground transition-colors hover:text-foreground lg:hidden"
        >
          <PanelLeft className="size-4 shrink-0" aria-hidden />
          <span>Browse this brain</span>
          <ChevronDown className={cn("ml-auto size-4 shrink-0 transition-transform", !treeOpen && "-rotate-90")} aria-hidden />
        </button>
        {/* The tree itself — hidden on mobile until the disclosure opens; always shown at lg+.
            TreePane needs a DEFINITE-height parent for its inner `overflow-y-auto` region (desktop
            gets it from the grid cell via `lg:h-full`; the landing's TreeRail bounds it with a fixed
            height). On mobile-open we bound it to `60dvh` so the tree scrolls internally instead of
            pushing the article far off-screen; `lg:h-full` restores the desktop full-height column. */}
        <div className={cn("min-h-0", treeOpen ? "block h-[60dvh]" : "hidden", "lg:block lg:h-full")}>
          <TreePane brainId={brainId} conceptId={conceptId} />
        </div>
      </div>

      {/* Center column — breadcrumbs on top, then the reading pane (+ an inline Connections slot). */}
      <div className="flex min-h-0 min-w-0 flex-col">
        <div className="flex min-h-[52px] items-center gap-3 border-b border-border px-5 py-3">
          <Breadcrumbs brainId={brainId} conceptId={conceptId} />
        </div>

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          {/* Reading pane — the concept detail / cited article. */}
          <div className="min-w-0 flex-1 overflow-y-auto px-6 py-6">
            <ConceptView brainId={brainId} nodeId={conceptId} />
          </div>

          {/* Connections drawer — collapsed by default (a slim right-edge handle), opens an
              additive panel: local-graph peek + depth stepper + linked-from-with-context. Additive,
              so opening it never hides the tree or the reading pane. Hidden below xl (like the old
              slot); on narrow viewports the tree + breadcrumbs are the navigation. */}
          <div data-testid="wiki-connections-drawer" className="contents">
            <ConnectionsDrawer brainId={brainId} nodeId={conceptId} />
          </div>
        </div>
      </div>
    </div>
  );
}
