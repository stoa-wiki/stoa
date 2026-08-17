import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { Breadcrumbs } from "@/views/wiki/Breadcrumbs";
import * as client from "@/api/client";
import type { ConceptsPage, Concept } from "@/api/types";

// The TRIMMED reading-workspace breadcrumb: for a concept it is exactly three crumbs —
// Wiki › <Type> › <Title> — with NO redundant "Concepts" crumb. "Wiki" returns to the landing;
// <Type> lands in the typed browse gallery; <Title> is the current (non-clickable) crumb.

function mkConcept(over: Partial<Concept> = {}): Concept {
  return {
    id: "c1", name: "Concept One", type: "concept", aliases: [], summary: "A summary.",
    degree: 1, claim_count: 2, ...over,
  };
}
function mkPage(concepts: Concept[]): ConceptsPage {
  return { concepts, total: concepts.length, types: [...new Set(concepts.map((c) => c.type))] };
}

function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location">{loc.pathname + loc.search}</div>;
}

function renderCrumbs(concept: Concept) {
  vi.spyOn(client, "listConcepts").mockResolvedValue(mkPage([concept]));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[`/brains/b1/wiki/concepts/${concept.id}`]}>
        <BrainProvider>
          <Routes>
            <Route
              path="/brains/:id/wiki/concepts/:conceptId"
              element={<><Breadcrumbs brainId="b1" conceptId={concept.id} /><LocationDisplay /></>}
            />
            <Route path="/brains/:id" element={<LocationDisplay />} />
          </Routes>
        </BrainProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("Breadcrumbs — trimmed Wiki › Type › Title", () => {
  it("renders exactly three crumbs (Wiki, the type, the title) with NO 'Concepts' crumb", async () => {
    renderCrumbs(mkConcept({ id: "c1", name: "Atlas", type: "project" }));
    // The type crumb depends on the async concept load — await it, then the rest is present.
    expect(await screen.findByRole("button", { name: /^Project$/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Wiki$/ })).toBeInTheDocument();
    // The title crumb is the current one — present, but not a link (assert the text shows).
    expect(screen.getByText("Atlas")).toBeInTheDocument();
    // The redundant "Concepts" crumb is trimmed away.
    expect(screen.queryByRole("button", { name: /^Concepts$/ })).not.toBeInTheDocument();
  });

  it("navigates back to the Wiki landing (clearing the concept) when Wiki is clicked", async () => {
    renderCrumbs(mkConcept({ id: "c1", name: "Atlas", type: "project" }));
    await userEvent.click(await screen.findByRole("button", { name: /^Wiki$/ }));
    const loc = screen.getByTestId("location").textContent ?? "";
    expect(loc).toContain("/brains/b1");
    expect(loc).toContain("tab=wiki");
    // The concept id is gone from the URL — we returned to the landing.
    expect(loc).not.toContain("concepts/c1");
  });

  it("navigates to the typed browse gallery (a distinct destination from Wiki) when the Type is clicked", async () => {
    renderCrumbs(mkConcept({ id: "c1", name: "Atlas", type: "project" }));
    await userEvent.click(await screen.findByRole("button", { name: /^Project$/ }));
    const loc = screen.getByTestId("location").textContent ?? "";
    expect(loc).toContain("tab=wiki");
    // It carries the type so the landing opens its browse gallery filtered — NOT the same URL as Wiki.
    expect(loc).toContain("browse=project");
  });
});
