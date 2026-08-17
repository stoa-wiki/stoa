import { useQuery } from "@tanstack/react-query";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { FileStack, Network, Share2 } from "lucide-react";
import { ViewSwitcher } from "@/components/patterns/ViewSwitcher";
import { getLog } from "../api/client";
import { conceptRoute } from "@/lib/deeplink";
import { useBrainState } from "../state/BrainContext";
import { GraphView } from "./wiki/GraphView";
import { KnowledgeLanding } from "./wiki/KnowledgeLanding";
import { SourcesBrowser } from "./wiki/SourcesBrowser";
import { WikiWorkspace } from "./wiki/WikiWorkspace";

/**
 * The Wiki tab — the ONE place to browse what a brain knows. Rebuilt as a 3-sub-tab surface:
 *
 *   [ Knowledge · Sources · Graph ]   (default Knowledge)
 *
 * tuned for an auto-generated, cited, typed KB. This module owns the SHELL — the sub-nav, `?wiki=`
 * URL persistence (so a sub-tab is deep-linkable and survives reload/Back), and dispatch to each
 * body. Knowledge is the Ask-hybrid landing (centered ask bar + provenance + pinned/most-
 * connected + recently-added + browse-all + empty state); Sources is still a placeholder a later
 * task fills in (the source browser/reader); Graph reuses the shipped `GraphView`.
 * Accepts an optional `brainId` (the workspace passes it); falls back to the active-brain context.
 *
 * Concept deep-link: the route `/brains/:id/wiki/concepts/:conceptId` opens a specific concept.
 * When `:conceptId` is present we render the reading WORKSPACE (foldered tree + breadcrumbs + reading
 * pane) INSTEAD of the Knowledge landing; absent → the landing (and the [Knowledge · Sources · Graph]
 * sub-nav) as before. `:conceptId` is read straight off the route via `useParams` — the concept route
 * maps to the same BrainWorkspace → WikiView tree, so the nested param is readable here.
 */
type WikiViewMode = "knowledge" | "sources" | "graph";

const VALID_WIKI_VIEWS = new Set<WikiViewMode>(["knowledge", "sources", "graph"]);

export function WikiView({ brainId: brainIdProp }: { brainId?: string } = {}) {
  const { activeBrainId } = useBrainState();
  const brainId = brainIdProp ?? activeBrainId;
  const navigate = useNavigate();

  // A concept deep-link is detected from the route param — its presence flips the whole tab into the
  // reading workspace (below), bypassing the sub-nav entirely.
  const { conceptId } = useParams<{ id: string; conceptId?: string }>();

  // The active sub-tab lives in the URL (`?wiki=…`) so it's deep-linkable and survives reload/Back.
  // Absent or unrecognized → the Knowledge landing. Switching tabs preserves the outer `?tab=wiki`
  // (and any other params) by building on the current search string.
  const [searchParams, setSearchParams] = useSearchParams();
  const wikiParam = searchParams.get("wiki");
  const view: WikiViewMode = VALID_WIKI_VIEWS.has(wikiParam as WikiViewMode)
    ? (wikiParam as WikiViewMode)
    : "knowledge";

  const setView = (v: WikiViewMode) => {
    const next = new URLSearchParams(searchParams);
    next.set("wiki", v);
    setSearchParams(next);
  };

  if (!brainId) {
    return <p className="p-6 text-muted-foreground">Select a brain to browse its wiki.</p>;
  }

  // A concept is open → the reading workspace (foldered tree + breadcrumbs + reading pane). This
  // replaces the whole landing/sub-nav surface; the tree + breadcrumbs are the navigation now.
  if (conceptId) {
    return (
      <div className="mx-auto max-w-[1320px] px-4 pb-10 pt-4">
        <WikiWorkspace brainId={brainId} conceptId={conceptId} />
      </div>
    );
  }

  return (
    // Mobile: px-4 (not px-5) so the centered 3-segment sub-nav + the card grids get ~8px more
    // width at 360px (the control is snug at 320px content otherwise); px-5 returns at sm+ (desktop
    // identical). The switcher itself is left as-is — it fits once the container isn't over-padded.
    <div className="mx-auto max-w-[1160px] px-4 pb-16 pt-5 sm:px-5">
      <div className="mb-4.5 flex justify-center">
        <ViewSwitcher<WikiViewMode>
          value={view}
          onChange={setView}
          options={[
            { value: "knowledge", label: <><Network className="size-3.5" aria-hidden /> Knowledge</> },
            { value: "sources", label: <><FileStack className="size-3.5" aria-hidden /> Sources</> },
            { value: "graph", label: <><Share2 className="size-3.5" aria-hidden /> Graph</> },
          ]}
        />
      </div>

      {/* Knowledge = the Ask-hybrid landing. Sources = the auto-categorized SourcesBrowser.
          Graph reuses the shipped GraphView. */}
      {view === "knowledge" ? (
        <KnowledgeLanding brainId={brainId} />
      ) : view === "sources" ? (
        <SourcesBrowser brainId={brainId} />
      ) : (
        <GraphView
          brainId={brainId}
          // Click a node in the graph → open that concept's page. GraphView reports the real NODE
          // ID (the same id the concept route is keyed on), so we navigate straight to the concept
          // deep-link; the route flips WikiView into the reading workspace (the ConceptView).
          onOpenNodeId={(nodeId) => navigate(conceptRoute(brainId, nodeId))}
          // The Connections drawer's "Open graph" deep-links here with a
          // `?graphq=<concept name>`; seed GraphView's in-graph search so it opens pre-filtered.
          initialQuery={searchParams.get("graphq") ?? undefined}
        />
      )}
    </div>
  );
}

/** Kept for the brain-scoped standalone Log route (was WikiView's Log toggle). The Wiki tab itself
 *  no longer surfaces the raw log — it's a maintenance detail, reachable if needed. */
export function LogPane({ brainId }: { brainId: string }) {
  const { data: entries = [], isLoading } = useQuery({
    queryKey: ["log", brainId],
    queryFn: () => getLog(brainId),
  });
  if (isLoading) return <p className="text-muted-foreground">Loading…</p>;
  if (entries.length === 0) return <p className="text-muted-foreground">No activity yet.</p>;
  return (
    <div className="flex flex-col gap-3">
      {entries.map((e, i) => (
        <div key={i}>
          <div className="key-label">{e.ts.slice(0, 10)} · {e.kind}</div>
          <div className="text-sm">{e.summary}</div>
        </div>
      ))}
    </div>
  );
}
