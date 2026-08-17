import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2, Search, X } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { getGraph } from "@/api/client";
import { KnowledgeGraph } from "@/components/graph/KnowledgeGraph";
import { typeColorVar, typeLabel } from "@/components/patterns/EntityType";

/**
 * The interactive knowledge graph. Wires `GET /brains/:id/graph` to the React Flow +
 * dagre `KnowledgeGraph`. The payload is ADAPTIVELY bounded by the backend (best-UX, no user knob):
 * a small brain arrives whole ("full"); a large one arrives as a top-N-by-degree core ("seeded")
 * and shows an "expand" affordance; double-clicking a node fetches its ego-subgraph (`focus`) so a
 * huge brain stays responsive. Single-click opens the node's wiki page. In-graph search dims
 * non-matches. Legend + both themes from the --chart-* palette. Fills the Wiki "Graph" view.
 */
export function GraphView({
  brainId,
  onOpenNodeId,
  initialQuery,
}: {
  brainId: string;
  onOpenNodeId: (nodeId: string) => void;
  /** Optionally SEED the in-graph search (e.g. the Connections drawer's "Open
   *  graph" passes the concept name via `?graphq=`, so the graph opens pre-filtered on it). */
  initialQuery?: string;
}) {
  const [query, setQuery] = useState(initialQuery ?? "");
  const [focus, setFocus] = useState<string | null>(null);

  const { data, isLoading, isError } = useQuery({
    queryKey: ["graph", brainId, focus],
    queryFn: () => getGraph(brainId, focus ? { focus, depth: 2 } : {}),
    enabled: !!brainId,
  });

  // The label of the focused node (for the "focused on X" banner), resolved from the payload.
  const focusLabel = useMemo(
    () => data?.nodes.find((n) => n.id === focus)?.label,
    [data, focus],
  );

  // The graph endpoint keys nodes by their real node id — the SAME id the concept route
  // (`conceptRoute`) expects — so we open a node by id directly, no label→slug round-trip. (The
  // slugified page path was a dead end: the concept route is id-keyed, not path-keyed.)
  const openNode = (id: string) => {
    if (data?.nodes.some((n) => n.id === id)) onOpenNodeId(id);
  };

  if (isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
      </div>
    );
  }
  if (isError || !data) {
    return (
      <div className="rounded-[var(--radius)] border border-destructive/40 bg-destructive-soft p-6 text-center">
        <p className="text-sm text-destructive">Couldn't load the graph. Refresh to try again.</p>
      </div>
    );
  }
  if (data.nodes.length === 0) {
    return (
      <div className="rounded-[var(--radius)] border border-dashed border-border bg-card/50 p-12 text-center">
        <p className="text-sm text-muted-foreground">
          The graph is empty. Ingest a couple of documents and stoa connects the concepts it finds.
        </p>
      </div>
    );
  }

  // Type legend — the distinct types actually present in this view.
  const presentTypes = Array.from(new Set(data.nodes.map((n) => n.type)));

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-2">
          <p className="flex items-center gap-1.5 text-[12.5px] text-muted-foreground">
            Drag a node to explore · click a neighbor to re-center · click the center to open its page.
          </p>
          <div className="flex flex-wrap items-center gap-3">
            {focus && (
              <button
                onClick={() => setFocus(null)}
                className="inline-flex items-center gap-1.5 rounded-full border border-secondary-brand/30 bg-secondary-brand-soft px-3 py-1 text-[12px] font-medium text-secondary-brand"
              >
                Focused on {focusLabel || "a concept"} <X className="size-3" aria-hidden /> clear
              </button>
            )}
            {data.truncated && !focus && (
              <span className="rounded-full bg-warn-soft px-3 py-1 text-[11.5px] text-ink-soft">
                Showing the {data.nodes.length} most-connected of {data.total_nodes} concepts · click a node to re-center on its neighborhood
              </span>
            )}
          </div>
        </div>
        {/* The in-graph search is a nice feature; make it prominent (larger, wider, with a
            clear affordance) rather than a small secondary input. On a phone it goes full-width so it
            doesn't overflow / crowd the wrapped header at 360px; from `sm` up it's the fixed 264px. */}
        <div className="relative w-full sm:w-auto">
          <Search className="absolute left-3 top-2.5 size-4 text-primary" aria-hidden />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Find in graph…"
            className="h-10 w-full rounded-[12px] border-line-strong bg-card pl-9 pr-8 text-[14px] shadow-sm focus-visible:border-primary sm:w-[264px]"
          />
          {query && (
            <button
              onClick={() => setQuery("")}
              aria-label="Clear graph search"
              className="absolute right-2.5 top-2.5 text-muted-foreground transition-colors hover:text-foreground"
            >
              <X className="size-4" aria-hidden />
            </button>
          )}
        </div>
      </div>

      <div className="flex flex-wrap gap-3 pb-2">
        {presentTypes.map((t) => (
          <span key={t} className="flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
            <span className="size-2.5 rounded-full" style={{ background: typeColorVar(t) }} aria-hidden />
            {typeLabel(t)}
          </span>
        ))}
      </div>

      {/* Responsive canvas height: on a phone a fixed 520px eats the whole viewport, so below
          `sm` it's a clamped fraction of the screen (the page still scrolls around it); from `sm` up
          it's the original fixed 520px — desktop is byte-identical. The wrapper owns the height and
          the graph fills it (height="100%"). */}
      <div className="relative h-[clamp(320px,50vh,440px)] overflow-hidden rounded-[var(--radius)] border border-border bg-card sm:h-[520px]">
        <KnowledgeGraph
          data={data}
          query={query}
          height="100%"
          onOpenNode={openNode}
          onExpandNode={(id) => setFocus(id)}
        />
      </div>
      {focus && (
        <div className="mt-3">
          <Button variant="secondary" size="sm" onClick={() => setFocus(null)}>
            Back to the whole graph
          </Button>
        </div>
      )}
    </div>
  );
}
