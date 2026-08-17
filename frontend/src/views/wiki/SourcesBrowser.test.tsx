import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { SourcesBrowser } from "@/views/wiki/SourcesBrowser";
import * as client from "@/api/client";
import type { SourceSummary } from "@/api/types";

// The Sources sub-tab's auto-categorized BROWSER: the brain's committed sources, grouped
// into card sections by their friendly `category` (e.g. "Meetings & Transcripts"), newest-first,
// each card a click-through to the source reader. We drive real behavior against a mocked listSources.

function mkSource(over: Partial<SourceSummary> = {}): SourceSummary {
  return {
    id: "s1", title: "Doc.pdf", category: "Specs & Docs", content_type: "spec",
    added_at: "2026-07-14T10:00:00Z", concept_count: 3, claim_count: 7, snippet: "A short snippet.",
    added_by: null, ...over,
  };
}

// A probe so a test can read the URL after a card click (navigation).
function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location">{loc.pathname + loc.search + loc.hash}</div>;
}

function renderBrowser(opts: { sources?: SourceSummary[] } = {}) {
  const sources = opts.sources ?? [
    mkSource({ id: "s1", title: "Design review.txt", category: "Meetings & Transcripts", concept_count: 9 }),
    mkSource({ id: "s2", title: "Spec.pdf", category: "Specs & Docs" }),
  ];
  vi.spyOn(client, "listSources").mockResolvedValue(sources);

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/brains/b1?tab=wiki&wiki=sources"]}>
        <BrainProvider>
          {/* LocationDisplay sits OUTSIDE Routes so it stays mounted after a card click navigates
              to /brains/:id/sources/:sourceId (which the single route below doesn't match). */}
          <Routes>
            <Route path="/brains/:id" element={<SourcesBrowser brainId="b1" />} />
            <Route path="/brains/:id/sources/:sourceId" element={<div>reader</div>} />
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

describe("SourcesBrowser — the auto-categorized Sources tab", () => {
  it("groups sources by category into card sections", async () => {
    renderBrowser();
    expect(await screen.findByText(/Meetings & Transcripts/)).toBeInTheDocument();
    expect(screen.getByText(/Specs & Docs/)).toBeInTheDocument();
    expect(screen.getByText(/Design review\.txt/)).toBeInTheDocument();
    expect(screen.getByText(/Spec\.pdf/)).toBeInTheDocument();
  });

  it("clicking a source card navigates to the source route", async () => {
    renderBrowser();
    await userEvent.click(await screen.findByText(/Design review\.txt/));
    const loc = screen.getByTestId("location").textContent ?? "";
    expect(loc).toContain("/brains/b1/sources/s1");
  });

  it("shows an empty state when the brain has no sources", async () => {
    renderBrowser({ sources: [] });
    expect(await screen.findByRole("heading", { name: /no sources|nothing here/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /drop in .* document/i })).toBeInTheDocument();
  });

  it("shows a per-source concept/claim count on each card", async () => {
    renderBrowser({ sources: [mkSource({ id: "s1", title: "Only.txt", concept_count: 4, claim_count: 11 })] });
    const card = (await screen.findByText(/Only\.txt/)).closest("button") as HTMLElement;
    expect(card).toHaveTextContent(/4 concepts/i);
    expect(card).toHaveTextContent(/11 claims/i);
  });

  it("orders known categories by the friendly order (Meetings & Transcripts before Specs & Docs)", async () => {
    renderBrowser({
      sources: [
        mkSource({ id: "s2", title: "Spec.pdf", category: "Specs & Docs" }),
        mkSource({ id: "s1", title: "Notes.txt", category: "Meetings & Transcripts" }),
      ],
    });
    await screen.findByText(/Meetings & Transcripts/);
    const meetings = screen.getByText(/Meetings & Transcripts/);
    const specs = screen.getByText(/Specs & Docs/);
    // Meetings & Transcripts precedes Specs & Docs in document order.
    expect(meetings.compareDocumentPosition(specs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("shows an actionable error state when the sources fail to load", async () => {
    vi.spyOn(client, "listSources").mockRejectedValue(new Error("API 500"));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/brains/b1"]}>
          <BrainProvider>
            <Routes>
              <Route path="/brains/:id" element={<SourcesBrowser brainId="b1" />} />
            </Routes>
          </BrainProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText(/couldn't load|couldn't open|try again/i)).toBeInTheDocument();
  });
});
