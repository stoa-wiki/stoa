import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { ConnectionsDrawer } from "@/views/wiki/ConnectionsDrawer";
import * as client from "@/api/client";
import type { ConceptDetail, GraphData } from "@/api/types";

// The Connections drawer: collapsed by default, opened via a handle. Open, it shows a
// local-graph PEEK (the shipped KnowledgeGraph, read-only) with a 1/2/3-hop DEPTH stepper that
// re-queries getGraph, plus "Linked from · with context" — the relation-labeled backlinks rendered
// as "<name> <relation> <conceptName>". There is deliberately NO "Related" list here (Related chips
// live inline in the ConceptView reading pane).

// React Flow needs layout APIs jsdom lacks; we assert on the WIRING (endpoint → peek), so stub the
// heavy canvas to a marker that keeps the real component's `knowledge-graph` testid.
vi.mock("@/components/graph/KnowledgeGraph", () => ({
  KnowledgeGraph: ({ data }: { data: { nodes: unknown[] } }) => (
    <div data-testid="knowledge-graph">{data.nodes.length} nodes</div>
  ),
}));

function mkConcept(over: Partial<ConceptDetail> = {}): ConceptDetail {
  return {
    id: "n1",
    name: "Atlas",
    type: "Project",
    aliases: [],
    summary: "Atlas is the core engine.",
    key_claims: [],
    // `related` is present in the payload but must NOT be rendered by the drawer.
    related: [{ id: "n9", name: "CRDT", type: "Concept", relation: "merges edits with" }],
    backlinks: [{ id: "n2", name: "Elena Vasquez", type: "Person", relation: "owns" }],
    built_from: [],
    page_path: "entities/atlas.md",
    ...over,
  };
}

function mkGraph(over: Partial<GraphData> = {}): GraphData {
  return {
    nodes: [{ id: "n1", label: "Atlas", type: "project" }],
    edges: [],
    mode: "focus",
    total_nodes: 1,
    truncated: false,
    focus: "n1",
    ...over,
  } as GraphData;
}

function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location">{loc.pathname + loc.search + loc.hash}</div>;
}

function renderDrawer(opts: {
  concept?: ConceptDetail;
  graph?: GraphData;
  conceptReject?: boolean;
  graphReject?: boolean;
} = {}) {
  if (opts.conceptReject) {
    vi.spyOn(client, "getConceptDetail").mockRejectedValue(new Error("API 404"));
  } else {
    vi.spyOn(client, "getConceptDetail").mockResolvedValue(opts.concept ?? mkConcept());
  }
  if (opts.graphReject) {
    vi.spyOn(client, "getGraph").mockRejectedValue(new Error("API 500"));
  } else {
    vi.spyOn(client, "getGraph").mockResolvedValue(opts.graph ?? mkGraph());
  }

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/brains/b1/wiki/concepts/n1"]}>
        <BrainProvider>
          <Routes>
            <Route
              path="/brains/:id/wiki/concepts/:conceptId"
              element={<ConnectionsDrawer brainId="b1" nodeId="n1" />}
            />
          </Routes>
          <LocationDisplay />
        </BrainProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("ConnectionsDrawer", () => {
  it("is collapsed by default — drawer content not visible until opened", async () => {
    renderDrawer();
    // the handle/toggle is present…
    expect(await screen.findByRole("button", { name: /connections/i })).toBeInTheDocument();
    // …but the graph peek + linked-from are not shown yet
    expect(screen.queryByTestId("knowledge-graph")).not.toBeInTheDocument();
  });

  it("opens on the handle and shows the local-graph peek + linked-from", async () => {
    renderDrawer();
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    expect(await screen.findByTestId("knowledge-graph")).toBeInTheDocument();
    // linked-from with the relation context sentence, e.g. "Elena Vasquez owns Atlas"
    expect(screen.getByText(/owns/i)).toBeInTheDocument();
    // (the name renders twice — the bold title + inside the context sentence)
    expect(screen.getAllByText(/Elena Vasquez/).length).toBeGreaterThan(0);
  });

  it("has a depth stepper that re-queries the peek", async () => {
    renderDrawer();
    const getGraph = vi.mocked(client.getGraph);
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    await screen.findByTestId("knowledge-graph");
    await userEvent.click(screen.getByRole("button", { name: /^3$|3 hops|depth 3/i }));
    await waitFor(() =>
      expect(getGraph).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ depth: 3 })),
    );
  });

  it("does NOT render a 'Related' list (that lives inline in ConceptView)", async () => {
    renderDrawer();
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    await screen.findByTestId("knowledge-graph");
    expect(screen.queryByText(/^related$/i)).not.toBeInTheDocument();
    // and the concept's `related` entry is not leaked into the drawer
    expect(screen.queryByText(/CRDT/)).not.toBeInTheDocument();
  });

  it("can be closed again after opening", async () => {
    renderDrawer();
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    expect(await screen.findByTestId("knowledge-graph")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /close connections|hide connections/i }));
    await waitFor(() => expect(screen.queryByTestId("knowledge-graph")).not.toBeInTheDocument());
  });

  it("a backlink click navigates to that concept", async () => {
    renderDrawer();
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    await screen.findByTestId("knowledge-graph");
    await userEvent.click(screen.getAllByText(/Elena Vasquez/)[0]);
    await waitFor(() =>
      expect(screen.getByTestId("location").textContent).toContain("/brains/b1/wiki/concepts/n2"),
    );
  });

  it("degrades quietly when the graph peek fails to load (no crash, a soft note)", async () => {
    renderDrawer({ graphReject: true });
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    // the peek is unavailable, but the drawer still renders + linked-from is intact
    expect(await screen.findByText(/graph.*unavailable|couldn't.*graph/i)).toBeInTheDocument();
    expect(screen.getAllByText(/Elena Vasquez/).length).toBeGreaterThan(0);
    expect(screen.queryByTestId("knowledge-graph")).not.toBeInTheDocument();
  });

  it("shows an empty linked-from state when nothing links here", async () => {
    renderDrawer({ concept: mkConcept({ backlinks: [] }) });
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    expect(await screen.findByText(/nothing links here/i)).toBeInTheDocument();
  });

  it("degrades quietly when the concept detail fails (linked-from empty, no crash)", async () => {
    renderDrawer({ conceptReject: true });
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    // the graph peek can still render (it only needs the node id)
    expect(await screen.findByTestId("knowledge-graph")).toBeInTheDocument();
    expect(screen.getByText(/nothing links here/i)).toBeInTheDocument();
  });

  // The drawer opens via a clean HORIZONTAL header toggle (icon + "Connections"
  // label), NOT the old rotated vertical-text edge tab. The toggle must be a normal button, and its
  // markup must not use CSS vertical writing-mode.
  it("opens via a horizontal 'Connections' toggle (no vertical writing-mode edge tab)", async () => {
    renderDrawer();
    const toggle = await screen.findByRole("button", { name: /connections/i });
    // a plain horizontal button — never the rotated vertical-text tab
    expect(toggle.innerHTML).not.toContain("writing-mode");
    expect(toggle.innerHTML).not.toContain("vertical-rl");
    // and it reads its label as normal text
    expect(toggle).toHaveTextContent(/connections/i);
    // it still opens the additive panel
    await userEvent.click(toggle);
    expect(await screen.findByTestId("knowledge-graph")).toBeInTheDocument();
  });

  // The linked-from relation ("owns") must be LEGIBLE (a readable muted tone,
  // consistent with the ConceptView related chips), never the near-invisible faint token.
  it("renders the linked-from relation legibly (readable muted tone, not faint)", async () => {
    renderDrawer();
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    await screen.findByTestId("knowledge-graph");
    const rel = screen.getByText("owns");
    expect(rel.className).toMatch(/text-muted-foreground/);
    expect(rel.className).not.toMatch(/ink-faint/);
  });

  // "Open graph" opens the Graph tab PRE-FILTERED on this concept: the URL
  // carries wiki=graph AND graphq=<concept name> so the graph's in-search seeds to it.
  it("'Open graph' navigates to the graph tab pre-filtered by the concept name (graphq)", async () => {
    renderDrawer();
    await userEvent.click(await screen.findByRole("button", { name: /connections/i }));
    await screen.findByTestId("knowledge-graph");
    await userEvent.click(screen.getByRole("button", { name: /open graph/i }));
    await waitFor(() => {
      const loc = screen.getByTestId("location").textContent ?? "";
      expect(loc).toContain("wiki=graph");
      expect(loc).toMatch(/graphq=Atlas/);
    });
  });
});
