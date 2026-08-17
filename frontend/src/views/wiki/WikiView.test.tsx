import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { TooltipProvider } from "@/components/ui/tooltip";
import { WikiView } from "@/views/WikiView";
import * as client from "@/api/client";
import type { Concept, ConceptsPage, ConceptDetail, PageDetail } from "@/api/types";

// The Wiki tab's SHELL: the [Knowledge · Sources · Graph] sub-nav, `?wiki=` URL
// persistence, and dispatch to the sub-tab bodies; Graph reuses the shipped GraphView.

// React Flow needs layout APIs jsdom lacks; the graph endpoint is what we assert on when a test
// wants real nodes, so stub the heavy canvas to a marker — we test the WIRING (endpoint → view).
vi.mock("@/components/graph/KnowledgeGraph", () => ({
  KnowledgeGraph: ({
    data,
    onOpenNode,
  }: {
    data: { nodes: { id: string; label: string }[] };
    onOpenNode?: (id: string) => void;
  }) => (
    <div data-testid="graph-canvas">
      {data.nodes.length} nodes
      {/* One button per node so a test can drive a node-open (calls onOpenNode with the node id). */}
      {data.nodes.map((n) => (
        <button key={n.id} data-testid={`open-${n.id}`} onClick={() => onOpenNode?.(n.id)}>
          {n.label}
        </button>
      ))}
    </div>
  ),
}));

// A tiny probe so a test can read the current URL after a sub-tab switch.
function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location">{loc.pathname + loc.search}</div>;
}

function renderWiki(initialEntry: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <BrainProvider>
          <WikiView brainId="b1" />
          <LocationDisplay />
        </BrainProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  // The Graph sub-tab reuses GraphView, which fetches on mount — return an empty graph so it
  // renders its (canvas-free) empty state and never touches the React Flow layout APIs jsdom lacks.
  vi.spyOn(client, "getGraph").mockResolvedValue({
    nodes: [], edges: [], mode: "full", total_nodes: 0, truncated: false, focus: null,
  });
});

describe("WikiView shell — [Knowledge · Sources · Graph] sub-nav", () => {
  it("defaults to the Knowledge sub-tab", async () => {
    renderWiki("/brains/b1?tab=wiki");
    expect(await screen.findByRole("tab", { name: /knowledge/i })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("wiki-knowledge")).toBeInTheDocument();
  });

  it("renders Sources and Graph sub-tabs", async () => {
    renderWiki("/brains/b1?tab=wiki");
    expect(screen.getByRole("tab", { name: /sources/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /graph/i })).toBeInTheDocument();
  });

  // The sub-nav (the [Knowledge · Sources · Graph] segmented control) is centered — its row wrapper
  // carries `justify-center` so the control sits in the middle of the landing, not left-aligned.
  it("centers the sub-nav row", async () => {
    renderWiki("/brains/b1?tab=wiki");
    const tablist = await screen.findByRole("tablist");
    // The ViewSwitcher (tablist) is the segmented control; its immediate row wrapper centers it.
    expect(tablist.parentElement).toHaveClass("justify-center");
  });

  it("honors ?wiki=graph on load", async () => {
    renderWiki("/brains/b1?tab=wiki&wiki=graph");
    expect(await screen.findByRole("tab", { name: /graph/i })).toHaveAttribute("aria-selected", "true");
  });

  // The Graph sub-tab reuses the shipped GraphView — the shell wires it to GET /graph.
  it("Graph sub-tab renders the graph from the endpoint", async () => {
    vi.spyOn(client, "getGraph").mockResolvedValue({
      nodes: [
        { id: "n1", label: "Bedrock", type: "organization" },
        { id: "n2", label: "Q3 Launch", type: "project" },
      ],
      edges: [{ id: "e1", source: "n1", target: "n2", relation: "supports" }],
      mode: "full", total_nodes: 2, truncated: false, focus: null,
    });
    renderWiki("/brains/b1?tab=wiki&wiki=graph");
    await waitFor(() => expect(screen.getByTestId("graph-canvas")).toHaveTextContent("2 nodes"));
  });

  // The Graph sub-tab's node-click opens that concept's page. GraphView's KnowledgeGraph
  // reports the clicked node's ID; WikiView navigates to the concept route (`/…/wiki/concepts/:id`),
  // which flips the tab into the reading workspace.
  it("Graph node-click navigates to the concept route (by node id)", async () => {
    vi.spyOn(client, "getGraph").mockResolvedValue({
      nodes: [{ id: "n5", label: "Atlas", type: "project" }],
      edges: [], mode: "full", total_nodes: 1, truncated: false, focus: null,
    });
    renderWiki("/brains/b1?tab=wiki&wiki=graph");
    await userEvent.click(await screen.findByTestId("open-n5"));
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent("/brains/b1/wiki/concepts/n5"),
    );
  });

  // The Graph sub-tab reads ?graphq= and seeds GraphView's in-graph search, so a
  // "Open graph" deep-link from the Connections drawer opens the graph pre-filtered on the concept.
  it("seeds the graph search from ?graphq=", async () => {
    vi.spyOn(client, "getGraph").mockResolvedValue({
      nodes: [{ id: "n1", label: "Bedrock", type: "organization" }],
      edges: [], mode: "full", total_nodes: 1, truncated: false, focus: null,
    });
    renderWiki("/brains/b1?tab=wiki&wiki=graph&graphq=Bedrock");
    const input = await screen.findByPlaceholderText(/find in graph/i);
    expect(input).toHaveValue("Bedrock");
  });

  it("switching sub-tabs updates the ?wiki= URL and preserves tab=wiki", async () => {
    renderWiki("/brains/b1?tab=wiki");
    await userEvent.click(screen.getByRole("tab", { name: /sources/i }));
    expect(await screen.findByRole("tab", { name: /sources/i })).toHaveAttribute("aria-selected", "true");
    const loc = screen.getByTestId("location").textContent ?? "";
    expect(loc).toContain("wiki=sources");
    expect(loc).toContain("tab=wiki");
    expect(screen.getByTestId("wiki-sources")).toBeInTheDocument();
  });

  it("prompts to select a brain when none active", () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <BrainProvider>
            <WikiView />
          </BrainProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText(/select a brain/i)).toBeInTheDocument();
  });
});

// A concept route (`/brains/:id/wiki/concepts/:conceptId`) opens the reading WORKSPACE
// (foldered tree + breadcrumbs + reading pane) instead of the Knowledge landing. WikiView reads
// `:conceptId` via useParams; absent → the landing (existing behavior).

function mkConcept(over: Partial<Concept> = {}): Concept {
  return {
    id: "c1", name: "Concept One", type: "concept", aliases: [], summary: "A summary.",
    degree: 1, claim_count: 2, ...over,
  };
}
function mkPage(concepts: Concept[]): ConceptsPage {
  return { concepts, total: concepts.length, types: [...new Set(concepts.map((c) => c.type))] };
}

function renderRouted(initialEntry: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <BrainProvider>
          <TooltipProvider delayDuration={0}>
            <Routes>
              <Route path="/brains/:id/wiki/concepts/:conceptId" element={<WikiView brainId="b1" />} />
              <Route path="/brains/:id" element={<WikiView brainId="b1" />} />
            </Routes>
            <LocationDisplay />
          </TooltipProvider>
        </BrainProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("WikiView — concept route opens the reading workspace", () => {
  beforeEach(() => {
    vi.spyOn(client, "listConcepts").mockResolvedValue(mkPage([mkConcept({ id: "n1", name: "Atlas", type: "project" })]));
    vi.spyOn(client, "listSources").mockResolvedValue([]);
    vi.spyOn(client, "listFavorites").mockResolvedValue([]);
    // The reading pane is now the real ConceptView, which loads the concept + its prose page.
    vi.spyOn(client, "getConceptDetail").mockResolvedValue({
      id: "n1", name: "Atlas", type: "project", aliases: [], summary: "Atlas is the engine.",
      key_claims: [], related: [], backlinks: [], built_from: [], page_path: "entities/atlas.md",
    } as ConceptDetail);
    vi.spyOn(client, "getPage").mockResolvedValue({
      path: "entities/atlas.md", kind: "entity", title: "Atlas", body: "Atlas prose.",
      updated_at: "2026-07-14T10:00:00Z", links: [], backlinks: [],
    } as PageDetail);
  });

  it("renders the workspace (tree + the ConceptView reading pane) on a concept route", async () => {
    renderRouted("/brains/b1/wiki/concepts/n1");
    // The workspace shell: the left tree and the real ConceptView reading pane.
    expect(await screen.findByTestId("wiki-tree")).toBeInTheDocument();
    const pane = await screen.findByTestId("wiki-reading-pane");
    // The concept detail loaded — its title renders in the pane.
    expect(pane).toHaveTextContent("Atlas");
    // NOT the Knowledge landing.
    expect(screen.queryByTestId("wiki-knowledge")).not.toBeInTheDocument();
  });

  it("renders the Knowledge landing (not the workspace) when no concept is open", async () => {
    renderRouted("/brains/b1?tab=wiki");
    expect(await screen.findByTestId("wiki-knowledge")).toBeInTheDocument();
    expect(screen.queryByTestId("wiki-tree")).not.toBeInTheDocument();
  });
});
