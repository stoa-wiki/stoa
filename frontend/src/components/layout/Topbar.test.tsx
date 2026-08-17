import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { CreateBrainProvider } from "@/components/brain/CreateBrainProvider";
import { ThemeProvider } from "@/theme";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Topbar } from "./Topbar";
import { __resetBrainUsageForTests, recordBrainUse } from "@/hooks/useBrainUsage";
import * as client from "@/api/client";
import * as instanceApi from "@/api/instance";

function wrap(initialPath = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <ThemeProvider>
      <TooltipProvider>
        <QueryClientProvider client={qc}>
          <BrainProvider>
            <MemoryRouter initialEntries={[initialPath]}>
              <CreateBrainProvider>
                <Topbar onOpenPalette={() => {}} />
              </CreateBrainProvider>
            </MemoryRouter>
          </BrainProvider>
        </QueryClientProvider>
      </TooltipProvider>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  __resetBrainUsageForTests();
  vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" } as never);
  vi.spyOn(client, "listBrains").mockResolvedValue([
    { id: "b1", name: "Research", description: "" },
    { id: "b2", name: "Product", description: "" },
  ] as never);
});

describe("Topbar — persistent brain selector", () => {
  it("the brain selector persists on a NON-brain page (the homepage)", async () => {
    wrap("/");
    // Even off a /brains/:id route, the switcher resolves + shows a brain.
    expect(await screen.findByRole("button", { name: /switch brain/i })).toBeInTheDocument();
  });

  it("auto-selects the MOST-USED brain (Product), not just the first", async () => {
    // Product (b2) has been opened more than Research (b1).
    recordBrainUse("b2");
    recordBrainUse("b2");
    recordBrainUse("b1");
    wrap("/");
    // The resolved crumb shows the most-used brain's name.
    expect(await screen.findByText("Product")).toBeInTheDocument();
  });

  // Mobile shell: below `sm` the right cluster collapses to icons (Search loses its "Search"
  // label + ⌘K kbd; Connect loses its text), but every affordance stays PRESENT + accessibly named
  // via aria-label. The collapse itself is CSS (`hidden sm:inline`) — not testable in jsdom's zero-
  // width layout — so we assert the durable contract: the controls still render with stable names.
  it("keeps the Search, Connect + Settings affordances present + accessibly named (mobile-collapse contract)", async () => {
    wrap("/");
    await screen.findByRole("button", { name: /switch brain/i });
    // Search stays reachable (icon-only on mobile) — the accessible name is breakpoint-independent.
    expect(screen.getByRole("button", { name: /open command palette/i })).toBeInTheDocument();
    // Connect stays reachable (icon-only on mobile) via its aria-label.
    expect(screen.getByRole("link", { name: /connect/i })).toBeInTheDocument();
    // Settings icon-button is always present.
    expect(screen.getByRole("button", { name: /^settings$/i })).toBeInTheDocument();
  });

  it("the workspace tabs are NOT inline in the top bar anymore (moved to the shared BrainTabStrip)", async () => {
    wrap("/");
    await screen.findByRole("button", { name: /switch brain/i });
    // The top bar no longer renders the Interact/Ingest/Wiki quick links — those now live in the ONE
    // shared BrainTabStrip (rendered by the AppShell below the top bar) so placement is consistent
    // everywhere. The Topbar in isolation therefore shows none of them.
    expect(screen.queryByRole("button", { name: /^interact$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^ingest$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^wiki$/i })).not.toBeInTheDocument();
  });
});

describe("Topbar — operator-configured nav links", () => {
  it("renders NO extra links when the instance provides an empty nav-links list (byte-identical self-host)", async () => {
    // Default beforeEach mock: getInstanceConfig → self-hosted with no nav_links. The top bar must show
    // only its own affordances (Search / Connect / Theme / Settings) and NOT invent any extra link.
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue(
      { hosting_edition: "self-hosted", nav_links: [] } as never);
    wrap("/");
    await screen.findByRole("button", { name: /open command palette/i });
    // General "nothing extra" guard: with an empty nav_links, ZERO operator links render, so the bar
    // is byte-identical to a default deployment. The only anchors are the fixed shell affordances —
    // the wordmark → Home and Connect — both accessibly named via aria-label; an operator nav link is
    // a bare <a>label</a> with no aria-label. Assert no such anchor exists (count 0), not merely the
    // absence of one specific link — so the test fails if ANY nav link leaked in.
    const operatorLinks = screen.getAllByRole("link").filter((a) => !a.getAttribute("aria-label"));
    expect(operatorLinks).toHaveLength(0);
  });

  it("renders the operator-provided nav links as plain <a href> links in the right cluster", async () => {
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue(
      { hosting_edition: "self-hosted", nav_links: [{ label: "Console", href: "/console" }] } as never);
    wrap("/");
    const link = await screen.findByRole("link", { name: "Console" });
    expect(link).toBeInTheDocument();
    // A real anchor to the operator-provided href (may be a different app/origin), not a hardcoded path.
    expect(link).toHaveAttribute("href", "/console");
  });

  it("renders every provided nav link (supports more than one)", async () => {
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({
      hosting_edition: "self-hosted",
      nav_links: [
        { label: "Console", href: "/console" },
        { label: "Docs", href: "https://docs.example" },
      ],
    } as never);
    wrap("/");
    expect(await screen.findByRole("link", { name: "Console" })).toHaveAttribute("href", "/console");
    expect(screen.getByRole("link", { name: "Docs" })).toHaveAttribute("href", "https://docs.example");
  });
});
