import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Share2, X, CornerUpLeft, Loader2, Network, Maximize2, AlertCircle,
} from "lucide-react";
import { getConceptDetail, getGraph } from "@/api/client";
import { KnowledgeGraph } from "@/components/graph/KnowledgeGraph";
import { EntityDot } from "@/components/patterns/EntityType";
import { conceptRoute } from "@/lib/deeplink";
import { cn } from "@/lib/utils";

/**
 * The Connections drawer. The right-hand "how is this concept wired?" panel of the Wiki
 * reading workspace, mirroring the mockup's `ctxDrawer()`. It is COLLAPSED BY DEFAULT — reading stays
 * calm; a single vertical handle on the right edge opens an ADDITIVE panel (it never unmounts or hides
 * the tree or the reading pane — the reading room stays put behind it). Opened, it shows two blocks:
 *
 *   1. LOCAL GRAPH — a small, read-only peek of the concept's neighborhood (the shipped
 *      `KnowledgeGraph`, `interactive={false}`), with a 1/2/3-hop DEPTH stepper. Changing depth
 *      re-queries `getGraph({ focus, depth })`, so the peek grows/shrinks its neighborhood in place.
 *      Clicking a node navigates to that concept; an "Open graph" button jumps to the full Graph tab.
 *
 *   2. LINKED FROM · WITH CONTEXT — the relationship-labeled backlinks. Each renders as a full
 *      sentence, "<name> <relation> <thisConcept>" (e.g. "Elena Vasquez owns Atlas"), so the incoming
 *      link carries its MEANING, not just a title. Clicking a backlink opens that concept.
 *
 * There is deliberately NO "Related" list here — the outgoing related-concept chips live inline in the
 * ConceptView reading pane (the user locked this: Related is not duplicated in the drawer).
 *
 * RESILIENCY: the graph peek and the concept detail load independently. A failed graph fetch degrades
 * to a quiet "graph unavailable" note (linked-from stays intact); a failed concept fetch leaves the
 * linked-from block empty ("Nothing links here yet") — the drawer never crashes the reading column.
 */
export function ConnectionsDrawer({
  brainId, nodeId, conceptName,
}: {
  brainId: string;
  nodeId: string;
  /** Optional — the concept's name for the "linked-from" sentences. Falls back to the shared
   *  `["concept", …]` query (TanStack dedupes) when not passed. */
  conceptName?: string;
}) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [depth, setDepth] = useState(2);

  // Shared with ConceptView via the identical query key → one fetch, cache-shared. Gives us the
  // backlinks (linked-from-with-context) and, when not passed a prop, the concept's own name.
  const conceptQ = useQuery({
    queryKey: ["concept", brainId, nodeId],
    queryFn: () => getConceptDetail(brainId, nodeId),
    enabled: !!brainId && !!nodeId,
  });
  const backlinks = conceptQ.data?.backlinks ?? [];
  const centerName = conceptName ?? conceptQ.data?.name ?? "this concept";
  const connectionCount = backlinks.length;

  // The local-graph peek: the concept's ego-subgraph, bounded to `depth` hops. Re-queries when depth
  // changes (the stepper). Only fetches once the drawer is open (don't pay for a hidden peek).
  const graphQ = useQuery({
    queryKey: ["graph-peek", brainId, nodeId, depth],
    queryFn: () => getGraph(brainId, { focus: nodeId, depth }),
    enabled: open && !!brainId && !!nodeId,
  });

  return (
    <>
      {/* Collapsed affordance is a clean HORIZONTAL toggle (icon + "Connections"
          label + a count), NOT the old rotated vertical-text edge tab. Opening it is purely additive —
          it does NOT touch the tree/reading pane.

          Mobile/tablet: Connections is DELIBERATELY a desktop/wide affordance — the handle is
          `hidden … xl:inline-flex`, so below xl (1280px) it's cleanly absent, not a dead/broken handle
          (when closed this component renders only this button, so below xl it contributes no layout box
          at all — no gap). This is a secondary "how is this wired?" peek (local-graph + backlinks); no
          data is lost on a phone because the same backlinks are reachable from the concept page's own
          content. Building a full mobile drawer is out of scope for this pass. */}
      {!open && (
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-expanded={false}
          aria-label="Show connections"
          className="group hidden h-fit shrink-0 items-center gap-2 self-start border-l border-border bg-secondary/20 px-3 py-2.5 text-[12.5px] font-medium text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/50 xl:inline-flex"
        >
          <Share2 className="size-4 shrink-0 text-primary" aria-hidden />
          <span>Connections</span>
          {connectionCount > 0 && (
            <span className="rounded-full bg-surface-2 px-1.5 py-0.5 text-[10.5px] font-semibold text-ink-soft">
              {connectionCount}
            </span>
          )}
        </button>
      )}

      {open && (
        <aside
          data-testid="wiki-connections-panel"
          className="flex w-[320px] shrink-0 flex-col border-l border-border bg-card"
        >
          {/* header */}
          <div className="flex items-center gap-2 border-b border-border px-4 py-3">
            <Share2 className="size-4 shrink-0 text-accent" aria-hidden />
            <span className="font-display text-[15px] text-foreground">Connections</span>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="Close connections"
              className="ml-auto rounded-md p-1 text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
            >
              <X className="size-4" aria-hidden />
            </button>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
            {/* 1 · Local graph — the read-only peek + the depth stepper */}
            <section>
              <div className="mb-2 flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-ink-faint">
                  <Share2 className="size-3 text-accent" aria-hidden />
                  Local graph
                </div>
                {/* depth stepper — 1/2/3 hops of neighborhood; changing it re-queries the peek */}
                <div
                  className="flex items-center gap-1 rounded-full border border-border bg-surface-2 px-1.5 py-0.5"
                  title="How many hops of neighborhood to show"
                >
                  <span className="pl-0.5 pr-1 text-[10.5px] font-medium text-ink-faint">depth</span>
                  {[1, 2, 3].map((d) => (
                    <button
                      key={d}
                      type="button"
                      onClick={() => setDepth(d)}
                      aria-pressed={depth === d}
                      aria-label={`Depth ${d}`}
                      className={cn(
                        "grid size-5 place-items-center rounded-full text-[11.5px] font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
                        depth === d
                          ? "bg-accent text-accent-foreground"
                          : "text-muted-foreground hover:bg-surface-hover hover:text-foreground",
                      )}
                    >
                      {d}
                    </button>
                  ))}
                </div>
              </div>

              {/* the peek itself — read-only KnowledgeGraph, small height; degrades to a soft note */}
              <div className="overflow-hidden rounded-[var(--radius)] border border-border bg-surface-2/40">
                {graphQ.isLoading ? (
                  <div className="flex h-[180px] items-center justify-center text-muted-foreground">
                    <Loader2 className="size-5 animate-spin" aria-hidden />
                  </div>
                ) : graphQ.isError || !graphQ.data || graphQ.data.nodes.length === 0 ? (
                  <div className="flex h-[180px] flex-col items-center justify-center gap-2 px-4 text-center">
                    <AlertCircle className="size-5 text-muted-foreground" aria-hidden />
                    <p className="text-[12px] text-muted-foreground">
                      {graphQ.isError
                        ? "The graph is unavailable right now."
                        : "No neighborhood to show yet."}
                    </p>
                  </div>
                ) : (
                  <KnowledgeGraph
                    data={graphQ.data}
                    height={180}
                    interactive={false}
                    onOpenNode={(id) => navigate(conceptRoute(brainId, id))}
                    onExpandNode={(id) => navigate(conceptRoute(brainId, id))}
                  />
                )}
              </div>

              <div className="mt-2 flex items-center justify-between gap-2">
                <p className="text-[11px] leading-snug text-ink-faint">
                  Centered on <span className="font-medium text-ink-soft">{centerName}</span> ·{" "}
                  {depth} hop{depth > 1 ? "s" : ""} of neighborhood.
                </p>
                <button
                  type="button"
                  // Open the full Graph tab PRE-FILTERED on this concept: pass the
                  // concept name as `graphq=` so GraphView seeds its in-graph search to it (dimming
                  // non-matches → this concept stands out). WikiView reads `?graphq=` → GraphView.
                  onClick={() =>
                    navigate(
                      `/brains/${brainId}?tab=wiki&wiki=graph&graphq=${encodeURIComponent(centerName)}`,
                    )
                  }
                  className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                >
                  <Maximize2 className="size-3" aria-hidden /> Open graph
                </button>
              </div>
            </section>

            {/* 2 · Linked from · with context — the relation-labeled backlinks as sentences */}
            <section className="mt-6">
              <div className="mb-2.5 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-ink-faint">
                <CornerUpLeft className="size-3 text-accent" aria-hidden />
                Linked from · {backlinks.length}
                <span className="font-medium normal-case tracking-normal text-muted-foreground">
                  · with context
                </span>
              </div>

              {backlinks.length ? (
                <div className="flex flex-col gap-2">
                  {backlinks.map((b) => (
                    <button
                      key={b.id}
                      type="button"
                      onClick={() => navigate(conceptRoute(brainId, b.id))}
                      className="rounded-[10px] border border-border bg-card px-3 py-2 text-left transition-colors hover:border-accent hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                    >
                      <div className="flex items-center gap-1.5 text-[12.5px] font-semibold text-foreground">
                        <EntityDot type={b.type} />
                        <span className="min-w-0 truncate">{b.name}</span>
                      </div>
                      {/* the context sentence: "<name> <relation> <thisConcept>".
                          The relation verb reads legibly (`text-muted-foreground`, consistent with the
                          ConceptView related chips) instead of the near-invisible neutral `text-accent`
                          it sat on before. */}
                      <div className="mt-1 text-[11.5px] leading-snug text-ink-soft">
                        {b.name}{" "}
                        {b.relation && (
                          <span className="italic text-muted-foreground">{b.relation}</span>
                        )}{" "}
                        {centerName}.
                      </div>
                    </button>
                  ))}
                </div>
              ) : (
                <p className="flex items-center gap-1.5 text-[12.5px] text-muted-foreground">
                  <Network className="size-3.5 text-ink-faint" aria-hidden />
                  Nothing links here yet.
                </p>
              )}
            </section>
          </div>
        </aside>
      )}
    </>
  );
}
