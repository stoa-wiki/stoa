import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { TooltipProvider } from "@/components/ui/tooltip";
import { KnowledgeLanding } from "@/views/wiki/KnowledgeLanding";
import * as client from "@/api/client";
import * as instance from "@/api/instance";
import type { SourceSummary, ConceptsPage, Concept, FavoriteItem, Brain } from "@/api/types";

// The Ask-hybrid Knowledge LANDING: a centered ask bar (hero), a provenance line, a
// Pinned/most-connected shelf, a "Recently added — with who" shelf, a "Browse all" reveal of the
// typed gallery, and the empty-brain onboarding. We drive real behavior against mocked endpoints.

function mkSource(over: Partial<SourceSummary> = {}): SourceSummary {
  return {
    id: "s1", title: "Doc.pdf", category: "document", content_type: "application/pdf",
    added_at: "2026-07-14T10:00:00Z", concept_count: 3, claim_count: 7, snippet: "",
    added_by: null, ...over,
  };
}
function mkConcept(over: Partial<Concept> = {}): Concept {
  return {
    id: "c1", name: "Concept One", type: "concept", aliases: [], summary: "A summary.",
    degree: 1, claim_count: 2, ...over,
  };
}
function mkPage(concepts: Concept[], total?: number): ConceptsPage {
  return { concepts, total: total ?? concepts.length, types: [...new Set(concepts.map((c) => c.type))] };
}

// A probe so a test can read the URL after the ask bar submits (navigation).
function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location">{loc.pathname + loc.search}</div>;
}

function renderLanding(opts: {
  sources?: SourceSummary[];
  page?: ConceptsPage;
  favorites?: FavoriteItem[];
} = {}) {
  const sources = opts.sources ?? [mkSource()];
  const page = opts.page ?? mkPage([mkConcept()]);
  const favorites = opts.favorites ?? [];

  vi.spyOn(client, "listSources").mockResolvedValue(sources);
  vi.spyOn(client, "listConcepts").mockResolvedValue(page);
  vi.spyOn(client, "listFavorites").mockResolvedValue(favorites);
  vi.spyOn(client, "getBrain").mockResolvedValue({ id: "b1", name: "My Brain", description: "" } as Brain);
  vi.spyOn(instance, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" });

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/brains/b1?tab=wiki"]}>
        <BrainProvider>
          <TooltipProvider delayDuration={0}>
            <Routes>
              <Route path="/brains/:id" element={<><KnowledgeLanding brainId="b1" /><LocationDisplay /></>} />
            </Routes>
          </TooltipProvider>
        </BrainProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("KnowledgeLanding — the Ask-hybrid Knowledge landing", () => {
  it("renders the centered ask bar and a provenance line with source + concept counts", async () => {
    renderLanding({
      sources: [mkSource({ id: "s1" }), mkSource({ id: "s2" }), mkSource({ id: "s3" })],
      page: mkPage([mkConcept()], 12),
    });
    expect(await screen.findByPlaceholderText(/ask .* or .* concept/i)).toBeInTheDocument();
    const prov = screen.getByText(/built by stoa from/i);
    expect(prov).toHaveTextContent(/3 sources/i);
    expect(prov).toHaveTextContent(/12 concepts/i);
  });

  it("submits a question to the existing ask flow (Interact tab) on Enter", async () => {
    renderLanding();
    const bar = await screen.findByPlaceholderText(/ask .* or .* concept/i);
    await userEvent.type(bar, "what is atlas?{Enter}");
    const loc = screen.getByTestId("location").textContent ?? "";
    expect(loc).toContain("tab=interact");
    expect(loc).toContain("ask=what");
  });

  it("shows recently-added rows with the uploader when present", async () => {
    renderLanding({
      sources: [mkSource({ title: "Spec.pdf", added_by: { id: "u1", name: "Alena" }, concept_count: 5 })],
      page: mkPage([mkConcept()], 4),
    });
    expect(await screen.findByText(/Spec\.pdf/)).toBeInTheDocument();
    expect(screen.getByText(/Alena/)).toBeInTheDocument();
  });

  it("shows 'added by you' when a recent source has no uploader", async () => {
    renderLanding({
      sources: [mkSource({ title: "Note.txt", added_by: null })],
      page: mkPage([mkConcept()], 4),
    });
    expect(await screen.findByText(/added by you/i)).toBeInTheDocument();
  });

  it("pinned falls back to most-connected concepts when there are no favorites", async () => {
    renderLanding({
      favorites: [],
      page: mkPage([
        mkConcept({ id: "c1", name: "Low Degree", degree: 1 }),
        mkConcept({ id: "c2", name: "Top Hub", degree: 9 }),
        mkConcept({ id: "c3", name: "Mid Node", degree: 4 }),
      ], 3),
    });
    // the fallback shelf is labeled + the highest-degree concept surfaces as a card
    expect(await screen.findByText(/most connected|start here|pinned/i)).toBeInTheDocument();
    expect(screen.getByText(/Top Hub/)).toBeInTheDocument();
  });

  it("renders favorite concepts as pinned cards when present", async () => {
    renderLanding({
      favorites: [{ item_type: "concept", item_ref: "c2", brain_id: "b1", title: "Starred Idea", subtitle: "concept" }],
      page: mkPage([
        mkConcept({ id: "c1", name: "Other" }),
        mkConcept({ id: "c2", name: "Starred Idea", summary: "The pinned one." }),
      ], 2),
    });
    expect(await screen.findByText("Pinned")).toBeInTheDocument();
    expect(screen.getByText(/Starred Idea/)).toBeInTheDocument();
  });

  it("shows the drop-a-doc onboarding when the brain has no concepts and no sources", async () => {
    renderLanding({ sources: [], page: mkPage([], 0) });
    expect(await screen.findByRole("heading", { name: /your wiki writes itself/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /drop in your first document/i })).toBeInTheDocument();
  });

  it("hides the foldered tree rail by default, and a toggle reveals then hides it", async () => {
    renderLanding({
      page: mkPage([mkConcept({ id: "c1", name: "Atlas", type: "project" })], 1),
    });
    // Landing is up (ask bar present) but the tree rail is collapsed — no tree, no filter box.
    await screen.findByPlaceholderText(/ask .* or .* concept/i);
    expect(screen.queryByTestId("wiki-tree")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/filter this brain/i)).not.toBeInTheDocument();

    // Click the slim "Browse" toggle → the tree rail (and its filter box) appears with a leaf.
    await userEvent.click(screen.getByRole("button", { name: /^browse$/i }));
    expect(await screen.findByTestId("wiki-tree")).toBeInTheDocument();
    expect(screen.getByLabelText(/filter this brain/i)).toBeInTheDocument();

    // Clicking the toggle again collapses the rail back.
    await userEvent.click(screen.getByRole("button", { name: /^browse$/i }));
    expect(screen.queryByTestId("wiki-tree")).not.toBeInTheDocument();
  });

  it("reveals the typed browse gallery when Browse all is clicked", async () => {
    renderLanding({
      page: mkPage([
        mkConcept({ id: "c1", name: "Atlas", type: "project" }),
        mkConcept({ id: "c2", name: "Marcus", type: "person" }),
      ], 12),
    });
    await userEvent.click(await screen.findByRole("button", { name: /browse all/i }));
    // a facet bar appears (All / Concepts / People / …)
    expect(screen.getByRole("button", { name: /concepts/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /people/i })).toBeInTheDocument();
  });
});
