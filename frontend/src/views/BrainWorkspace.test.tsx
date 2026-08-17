import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { BrainProvider } from "../state/BrainContext";
import { TooltipProvider } from "../components/ui/tooltip";
import { BrainWorkspace } from "./BrainWorkspace";
import { BrainIngestRedirect } from "./BrainIngestRedirect";
import { BrainTabStrip } from "../components/layout/BrainTabStrip";
import * as client from "../api/client";
import * as settingsApi from "../api/settings";
import * as instanceApi from "../api/instance";

// The tab STRIP moved to the AppShell (the shared BrainTabStrip, rendered once app-wide) — so the
// workspace test wrapper renders it alongside the routed view, mirroring the real shell
// composition (strip below the top bar, then the routed content).
function wrap(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <BrainProvider>
          <MemoryRouter initialEntries={[path]}>
            <BrainTabStrip />
            <Routes>
              <Route path="/brains/:id" element={<BrainWorkspace />} />
              {/* The magic-link deep-link (/brains/:id/ingest) canonicalises to ?tab=ingest. */}
              <Route path="/brains/:id/ingest" element={<BrainIngestRedirect />} />
            </Routes>
          </MemoryRouter>
        </BrainProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(client, "getBrain").mockResolvedValue({ id: "b1", name: "Research", description: "papers" } as never);
  vi.spyOn(client, "listBrains").mockResolvedValue([{ id: "b1", name: "Research", description: "papers" }] as never);
  vi.spyOn(client, "listPages").mockResolvedValue([] as never);
  vi.spyOn(client, "listAwaitingReview").mockResolvedValue([] as never);
  vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" } as never);
  // Interact tab reads a brain model default indirectly via useAskStream; no network needed here.
  vi.spyOn(settingsApi, "getBrainModels").mockResolvedValue({
    stages: { chat: { model: "bedrock/x", provider: "bedrock" } },
    embedder: { model: "bedrock/e", provider: "bedrock", dim: 1024 },
    reranker: { model: "", provider: "" },
  } as never);
});

describe("BrainWorkspace — 4-tab shell", () => {
  it("shows the brain name in the switcher and the four tabs (Interact default)", async () => {
    wrap("/brains/b1");
    // The four tabs of the new IA.
    expect(await screen.findByRole("button", { name: /interact/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /ingest/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^wiki$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /settings/i })).toBeInTheDocument();
    // Interact is the default tab — its landing greeting mentions the brain.
    expect(await screen.findByRole("heading", { name: /ask research anything/i })).toBeInTheDocument();
  });

  it("switching to Wiki shows the view-switcher; to Settings shows the hosting badge", async () => {
    wrap("/brains/b1");
    await userEvent.click(await screen.findByRole("button", { name: /^wiki$/i }));
    // The Wiki tab's sub-nav is [Knowledge · Sources · Graph] (Knowledge default).
    expect(await screen.findByRole("tab", { name: /knowledge/i })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /settings/i }));
    // Settings surfaces the "Where it lives" section + the read-only badge (self-hosted here).
    expect(await screen.findByText(/where it lives/i)).toBeInTheDocument();
    expect(screen.getAllByText(/self-hosted/i).length).toBeGreaterThan(0);
  });

  it("?tab=settings deep-links straight into Settings", async () => {
    wrap("/brains/b1?tab=settings");
    expect(await screen.findByText(/where it lives/i)).toBeInTheDocument();
  });

  describe("?upload=1 / ingest magic-link", () => {
    it("?upload=1 opens the Ingest tab (the file upload UI)", async () => {
      wrap("/brains/b1?upload=1");
      expect(await screen.findByTestId("add-source-upload")).toBeInTheDocument();
    });

    it("the /brains/:id/ingest magic link canonicalises to the Ingest tab", async () => {
      wrap("/brains/b1/ingest");
      expect(await screen.findByTestId("add-source-upload")).toBeInTheDocument();
    });

    it("without the param the Interact tab shows (no upload UI)", async () => {
      wrap("/brains/b1");
      expect(await screen.findByRole("heading", { name: /ask research anything/i })).toBeInTheDocument();
      expect(screen.queryByTestId("add-source-upload")).not.toBeInTheDocument();
    });
  });
});
