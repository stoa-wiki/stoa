import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { HistoryStrip } from "@/views/wiki/HistoryStrip";
import * as client from "@/api/client";
import * as auth from "@/api/auth";
import type { HistoryEvent } from "@/api/types";

// The inline, collapsed-by-default History strip that lives directly under the concept's
// facts card. It expands into a timeline of how the concept's facts EVOLVED — only the two event
// kinds the real backend emits: `add` ("Added") and `supersede` ("Updated"). On a SHARED brain
// (≥1 grant) each event carries per-person attribution + a "tracked per person" badge; on a solo
// brain that attribution is omitted entirely (no "you" noise). We drive real behavior against the
// mocked `getConceptHistory` + `listGrants` endpoints.

// Newest-first, mirroring the real endpoint's ordering.
const EVENTS: HistoryEvent[] = [
  {
    kind: "add",
    text: "Meridian is a hard dependency",
    at: "2026-06-24T10:00:00Z",
    source_id: "s1",
    source_title: "Weekly sync.txt",
    added_by: { id: "u1", name: "Elena" },
  },
  {
    kind: "supersede",
    text: "ship quarter Q2→Q3",
    at: "2026-06-10T10:00:00Z",
    source_id: "s2",
    source_title: "Design review.txt",
    added_by: null, // null attribution → "you" on a shared brain
  },
];

function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location">{loc.pathname + loc.search + loc.hash}</div>;
}

function renderStrip(
  opts: {
    events?: HistoryEvent[];
    grants?: auth.Grant[];
  } = {},
) {
  vi.spyOn(client, "getConceptHistory").mockResolvedValue(opts.events ?? EVENTS);
  vi.spyOn(auth, "listGrants").mockResolvedValue(
    // shared by default (HistoryStrip only reads .length to decide "shared vs solo")
    opts.grants ?? [{ identity_id: "u1", role: "editor", display_name: "", email: "" }],
  );

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/brains/b1/wiki/concepts/n1"]}>
        <BrainProvider>
          <Routes>
            <Route
              path="/brains/:id/wiki/concepts/:conceptId"
              element={<HistoryStrip brainId="b1" nodeId="n1" />}
            />
            {/* the source deep-link target — a marker so navigation resolves to a real route */}
            <Route path="/brains/:id/sources/:sourceId" element={<div>source page</div>} />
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

describe("HistoryStrip", () => {
  it("is collapsed by default — the timeline is not visible until expanded", async () => {
    renderStrip(); // grants: shared
    expect(await screen.findByRole("button", { name: /history/i })).toBeInTheDocument();
    expect(screen.queryByText(/Meridian is a hard dependency/)).not.toBeInTheDocument();
  });

  it("expands to show the timeline on click", async () => {
    renderStrip();
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    expect(await screen.findByText(/Meridian is a hard dependency/)).toBeInTheDocument();
    expect(screen.getByText(/Weekly sync\.txt/)).toBeInTheDocument(); // source per event
  });

  it("navigates to the source when a timeline source pill is clicked", async () => {
    renderStrip();
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    await userEvent.click(await screen.findByRole("button", { name: /Weekly sync\.txt/ }));
    expect(screen.getByTestId("location")).toHaveTextContent("/brains/b1/sources/s1");
  });

  it("shows per-user attribution + a 'tracked per person' badge on a SHARED brain", async () => {
    renderStrip(); // listGrants → [{identity_id, role}]  (shared)
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    expect(await screen.findByText(/Elena/)).toBeInTheDocument(); // added_by name
    expect(screen.getByText(/added by you/i)).toBeInTheDocument(); // null added_by → "you"
    expect(screen.getByText(/tracked per person/i)).toBeInTheDocument();
  });

  it("OMITS attribution on a solo brain (no grants)", async () => {
    renderStrip({ grants: [] });
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    expect(screen.queryByText(/tracked per person/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/added by you/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Elena/)).not.toBeInTheDocument();
    // but the timeline + sources still render
    expect(screen.getByText(/Weekly sync\.txt/)).toBeInTheDocument();
  });

  it("stays fail-safe (NOT shared) when the grants lookup fails", async () => {
    vi.spyOn(client, "getConceptHistory").mockResolvedValue(EVENTS);
    vi.spyOn(auth, "listGrants").mockRejectedValue(new Error("API 403: forbidden"));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/brains/b1/wiki/concepts/n1"]}>
          <BrainProvider>
            <HistoryStrip brainId="b1" nodeId="n1" />
          </BrainProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    // grants failed → treat as solo → no attribution, but the timeline is intact
    expect(await screen.findByText(/Meridian is a hard dependency/)).toBeInTheDocument();
    expect(screen.queryByText(/tracked per person/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/added by you/i)).not.toBeInTheDocument();
  });

  it("renders nothing when there is no history", async () => {
    renderStrip({ events: [] });
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /history/i })).not.toBeInTheDocument(),
    );
    expect(screen.queryByText(/Meridian is a hard dependency/)).not.toBeInTheDocument();
  });

  it("renders nothing (degrades quietly) when the history fetch fails", async () => {
    vi.spyOn(client, "getConceptHistory").mockRejectedValue(new Error("API 500: boom"));
    vi.spyOn(auth, "listGrants").mockResolvedValue([]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/brains/b1/wiki/concepts/n1"]}>
          <BrainProvider>
            <HistoryStrip brainId="b1" nodeId="n1" />
          </BrainProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /history/i })).not.toBeInTheDocument(),
    );
  });

  it("shows an 'Updated' treatment for supersede events and 'Added' for add", async () => {
    renderStrip();
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    // exact-match the kind labels so "added by …" attribution copy can't collide with them
    expect(await screen.findByText("Updated")).toBeInTheDocument(); // supersede
    expect(screen.getByText("Added")).toBeInTheDocument(); // add
  });

  it("names what replaced a superseded fact when the backend provides superseded_by_text", async () => {
    renderStrip({
      events: [
        {
          kind: "supersede",
          text: "ships Q2",
          at: "2026-06-10T10:00:00Z",
          source_id: null,
          source_title: null,
          added_by: null,
          superseded_by_text: "ships Q3",
        },
      ],
    });
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    expect(await screen.findByText(/ships Q2/)).toBeInTheDocument();       // the retired fact
    expect(screen.getByText(/replaced by.*ships Q3/i)).toBeInTheDocument(); // what came next
  });

  it("a legacy supersede (no superseded_by_text) shows no 'replaced by' line", async () => {
    renderStrip({
      events: [
        {
          kind: "supersede",
          text: "old fact",
          at: "2026-06-10T10:00:00Z",
          source_id: null,
          source_title: null,
          added_by: null,
        },
      ],
    });
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    expect(await screen.findByText(/old fact/)).toBeInTheDocument();
    expect(screen.queryByText(/replaced by/i)).not.toBeInTheDocument();
  });

  it("renders an unknown event kind generically instead of crashing", async () => {
    renderStrip({
      events: [
        {
          kind: "mystery",
          text: "a future event kind",
          at: null,
          source_id: null,
          source_title: null,
          added_by: null,
        },
      ],
    });
    await userEvent.click(await screen.findByRole("button", { name: /history/i }));
    expect(await screen.findByText(/a future event kind/)).toBeInTheDocument();
  });
});
