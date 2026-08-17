import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { TooltipProvider } from "@/components/ui/tooltip";
import { TreePane } from "@/views/wiki/TreePane";
import * as client from "@/api/client";
import type { SourceSummary, ConceptsPage, Concept, FavoriteItem } from "@/api/types";

// The reading-workspace TREE: Pinned (favorites) · Concepts grouped by type · Sources
// grouped by category, with a filter box, collapsible groups, auto-expand-to-the-open-concept, and
// leaf clicks that navigate to the concept / source deep-links. We drive real behavior against
// mocked endpoints (no new search backend).

function mkConcept(over: Partial<Concept> = {}): Concept {
  return {
    id: "c1", name: "Concept One", type: "concept", aliases: [], summary: "A summary.",
    degree: 1, claim_count: 2, ...over,
  };
}
function mkSource(over: Partial<SourceSummary> = {}): SourceSummary {
  return {
    id: "s1", title: "Doc.pdf", category: "Specs", content_type: "application/pdf",
    added_at: "2026-07-14T10:00:00Z", concept_count: 3, claim_count: 7, snippet: "",
    added_by: null, ...over,
  };
}
function mkPage(concepts: Concept[], total?: number): ConceptsPage {
  return { concepts, total: total ?? concepts.length, types: [...new Set(concepts.map((c) => c.type))] };
}

function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location">{loc.pathname + loc.search}</div>;
}

function renderTree(opts: {
  conceptId?: string;
  concepts?: Concept[];
  sources?: SourceSummary[];
  favorites?: FavoriteItem[];
} = {}) {
  const concepts = opts.concepts ?? [
    mkConcept({ id: "c1", name: "Project Atlas", type: "project" }),
    mkConcept({ id: "c2", name: "Marcus Chen", type: "person" }),
  ];
  const sources = opts.sources ?? [mkSource({ id: "s1", title: "Launch memo", category: "Specs" })];
  const favorites = opts.favorites ?? [];

  vi.spyOn(client, "listConcepts").mockResolvedValue(mkPage(concepts, concepts.length));
  vi.spyOn(client, "listSources").mockResolvedValue(sources);
  vi.spyOn(client, "listFavorites").mockResolvedValue(favorites);

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const path = opts.conceptId
    ? `/brains/b1/wiki/concepts/${opts.conceptId}`
    : "/brains/b1?tab=wiki";
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <BrainProvider>
          <TooltipProvider delayDuration={0}>
            <Routes>
              <Route
                path="/brains/:id/wiki/concepts/:conceptId"
                element={<TreePane brainId="b1" conceptId={opts.conceptId} />}
              />
              <Route path="/brains/:id" element={<TreePane brainId="b1" conceptId={opts.conceptId} />} />
              {/* The source deep-link target — just a marker so navigation resolves to a real route. */}
              <Route path="/brains/:id/sources/:sourceId" element={<div>source page</div>} />
            </Routes>
            {/* Outside Routes so it survives navigation to any URL (reads the URL after a leaf click). */}
            <LocationDisplay />
          </TooltipProvider>
        </BrainProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("TreePane — the foldered wiki tree", () => {
  it("renders a Concepts section grouped by type with the concept leaf under its type group", async () => {
    renderTree();
    // The section header + a type group (Project) containing the Project Atlas leaf.
    expect(await screen.findByText("Concepts")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Project.*1/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Project Atlas/ })).toBeInTheDocument();
  });

  it("renders a Sources section grouped by category", async () => {
    renderTree();
    expect(await screen.findByText("Sources")).toBeInTheDocument();
    // The category group + its source leaf.
    expect(screen.getByRole("button", { name: /Specs.*1/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Launch memo/ })).toBeInTheDocument();
  });

  it("filters leaves as you type in the filter box", async () => {
    renderTree();
    await screen.findByRole("button", { name: /Project Atlas/ });
    const filter = screen.getByPlaceholderText(/filter this brain/i);
    await userEvent.type(filter, "atlas");
    // Only the matching concept remains; the other concept + source drop out.
    expect(screen.getByRole("button", { name: /Project Atlas/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Marcus Chen/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Launch memo/ })).not.toBeInTheDocument();
  });

  it("navigates to the concept deep-link when a concept leaf is clicked", async () => {
    renderTree();
    await userEvent.click(await screen.findByRole("button", { name: /Project Atlas/ }));
    expect(screen.getByTestId("location").textContent).toBe("/brains/b1/wiki/concepts/c1");
  });

  it("navigates to the source deep-link when a source leaf is clicked", async () => {
    renderTree();
    await userEvent.click(await screen.findByRole("button", { name: /Launch memo/ }));
    expect(screen.getByTestId("location").textContent).toBe("/brains/b1/sources/s1");
  });

  it("auto-expands the group containing the open concept and highlights the active leaf", async () => {
    // c2 (Marcus Chen, Person) is open — the Person group opens; the leaf is marked active.
    renderTree({ conceptId: "c2" });
    const activeLeaf = await screen.findByRole("button", { name: /Marcus Chen/ });
    // The active leaf is visibly current (aria-current) so the reader knows where they are.
    expect(activeLeaf).toHaveAttribute("aria-current", "page");
    // Its group is expanded (the group button is not collapsed) — the leaf is reachable.
    const personGroup = screen.getByRole("button", { name: /Person.*1/i });
    expect(personGroup).toHaveAttribute("aria-expanded", "true");
  });

  it("collapses sibling groups when a concept is open (auto-reveal only the active branch)", async () => {
    renderTree({
      conceptId: "c2",
      concepts: [
        mkConcept({ id: "c1", name: "Project Atlas", type: "project" }),
        mkConcept({ id: "c2", name: "Marcus Chen", type: "person" }),
      ],
    });
    await screen.findByRole("button", { name: /Marcus Chen/ });
    // The non-active Project group is collapsed on load (siblings collapse around the active branch).
    const projectGroup = screen.getByRole("button", { name: /Project.*1/i });
    expect(projectGroup).toHaveAttribute("aria-expanded", "false");
  });

  it("shows a Pinned section for favorite concepts", async () => {
    renderTree({
      favorites: [{ item_type: "concept", item_ref: "c1", brain_id: "b1", title: "Project Atlas" }],
    });
    expect(await screen.findByText(/pinned/i)).toBeInTheDocument();
  });
});
