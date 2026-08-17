import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { GraphView } from "@/views/wiki/GraphView";
import * as client from "@/api/client";
import type { GraphData } from "@/api/types";

// GraphView accepts an optional `initialQuery` that SEEDS its in-graph search
// input, so "Open graph" from the Connections drawer can pre-filter the graph on a concept name
// (dimming non-matches so the concept stands out). We stub the heavy React Flow canvas — the search
// input is plain DOM and is all we assert here.

vi.mock("@/components/graph/KnowledgeGraph", () => ({
  KnowledgeGraph: ({ query }: { query?: string }) => (
    <div data-testid="knowledge-graph" data-query={query ?? ""} />
  ),
}));

function mkGraph(over: Partial<GraphData> = {}): GraphData {
  return {
    nodes: [
      { id: "n1", label: "Atlas", type: "project" },
      { id: "n2", label: "CRDT", type: "concept" },
    ],
    edges: [],
    mode: "full",
    total_nodes: 2,
    truncated: false,
    focus: null,
    ...over,
  } as GraphData;
}

function renderGraph(initialQuery?: string) {
  vi.spyOn(client, "getGraph").mockResolvedValue(mkGraph());
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <GraphView brainId="b1" onOpenNodeId={() => {}} initialQuery={initialQuery} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("GraphView — initialQuery seeds the in-graph search", () => {
  it("seeds the 'Find in graph…' input with initialQuery", async () => {
    renderGraph("Atlas");
    const input = await screen.findByPlaceholderText(/find in graph/i);
    expect(input).toHaveValue("Atlas");
  });

  it("leaves the search empty when no initialQuery is given", async () => {
    renderGraph();
    const input = await screen.findByPlaceholderText(/find in graph/i);
    expect(input).toHaveValue("");
  });
});
