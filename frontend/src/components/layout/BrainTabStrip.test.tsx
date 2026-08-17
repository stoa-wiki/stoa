import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { BrainTabStrip } from "./BrainTabStrip";
import { __resetBrainUsageForTests } from "@/hooks/useBrainUsage";
import * as client from "@/api/client";

// A tiny probe that echoes the current URL so we can assert where a tab click navigates.
function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="loc">{loc.pathname + loc.search}</div>;
}

function wrap(initialPath = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BrainProvider>
        <MemoryRouter initialEntries={[initialPath]}>
          <Routes>
            <Route path="*" element={<><BrainTabStrip /><LocationProbe /></>} />
          </Routes>
        </MemoryRouter>
      </BrainProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  __resetBrainUsageForTests();
  vi.spyOn(client, "listBrains").mockResolvedValue([
    { id: "b1", name: "Research", description: "" },
    { id: "b2", name: "Product", description: "" },
  ] as never);
});

describe("BrainTabStrip — the ONE consistent brain tab strip (nav consistency)", () => {
  it("renders all four tabs once a brain is resolved (works OFF the workspace, e.g. on Home)", async () => {
    wrap("/");
    expect(await screen.findByRole("button", { name: /^interact$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^ingest$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^wiki$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^settings$/i })).toBeInTheDocument();
  });

  it("clicking a tab navigates to /brains/:id?tab=<tab> (pulls into the workspace from Home)", async () => {
    const user = userEvent.setup();
    wrap("/");
    await user.click(await screen.findByRole("button", { name: /^wiki$/i }));
    // With no recorded usage the resolver picks the FIRST brain (b1) — the click lands on its Wiki tab.
    await waitFor(() => expect(screen.getByTestId("loc")).toHaveTextContent("/brains/b1?tab=wiki"));
  });

  it("carries the active chat conversation (?c=) across a tab switch", async () => {
    const user = userEvent.setup();
    wrap("/brains/b1?tab=interact&c=conv-42");
    await user.click(await screen.findByRole("button", { name: /^ingest$/i }));
    // Switching to Ingest preserves ?c= so returning to Interact restores the same conversation.
    await waitFor(() => expect(screen.getByTestId("loc")).toHaveTextContent("/brains/b1?tab=ingest&c=conv-42"));
  });

  it("omits ?c= when there is no active conversation", async () => {
    const user = userEvent.setup();
    wrap("/brains/b1?tab=interact");
    await user.click(await screen.findByRole("button", { name: /^wiki$/i }));
    await waitFor(() => {
      const loc = screen.getByTestId("loc").textContent ?? "";
      expect(loc).toContain("/brains/b1?tab=wiki");
      expect(loc).not.toContain("c=");
    });
  });

  it("inside the workspace, the URL ?tab marks the active tab (aria-current=page)", async () => {
    wrap("/brains/b1?tab=ingest");
    const ingest = await screen.findByRole("button", { name: /^ingest$/i });
    expect(ingest).toHaveAttribute("aria-current", "page");
    // A non-active tab isn't marked current.
    expect(screen.getByRole("button", { name: /^wiki$/i })).not.toHaveAttribute("aria-current");
  });

  it("inside the workspace with no ?tab, Interact is the active default", async () => {
    wrap("/brains/b1");
    const interact = await screen.findByRole("button", { name: /^interact$/i });
    expect(interact).toHaveAttribute("aria-current", "page");
  });

  // A concept deep-link (`/brains/:id/wiki/concepts/:conceptId`) carries NO `?tab=`, yet it is
  // inherently the Wiki tab — the strip must highlight Wiki, not fall through to Interact.
  it("highlights Wiki (not Interact) on a concept deep-link route", async () => {
    wrap("/brains/b1/wiki/concepts/n1");
    const wiki = await screen.findByRole("button", { name: /^wiki$/i });
    expect(wiki).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: /^interact$/i })).not.toHaveAttribute("aria-current");
  });

  // A source view (`/brains/:id/sources/:sourceId`) likewise carries no `?tab=` and is Wiki-owned.
  it("highlights Wiki (not Interact) on a source view route", async () => {
    wrap("/brains/b1/sources/s1");
    const wiki = await screen.findByRole("button", { name: /^wiki$/i });
    expect(wiki).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: /^interact$/i })).not.toHaveAttribute("aria-current");
  });

  // Regression: the plain workspace with an explicit ?tab=interact still highlights Interact.
  it("still highlights Interact on the plain workspace with ?tab=interact", async () => {
    wrap("/brains/b1?tab=interact");
    const interact = await screen.findByRole("button", { name: /^interact$/i });
    expect(interact).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: /^wiki$/i })).not.toHaveAttribute("aria-current");
  });

  it("renders nothing when there are no brains to resolve (no empty chrome)", async () => {
    vi.spyOn(client, "listBrains").mockResolvedValue([] as never);
    const { container } = wrap("/");
    // Give the query a tick; with zero brains nothing is resolvable → the strip renders null.
    await waitFor(() => expect(screen.queryByRole("button", { name: /^interact$/i })).not.toBeInTheDocument());
    expect(container.querySelector('[aria-current]')).toBeNull();
  });
});
