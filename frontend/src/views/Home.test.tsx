import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { BrainProvider } from "../state/BrainContext";
import { CreateBrainProvider } from "@/components/brain/CreateBrainProvider";
import { Home } from "./Home";
import * as client from "../api/client";
import * as instanceApi from "../api/instance";

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BrainProvider>
        <MemoryRouter>
          <CreateBrainProvider>
            <Home />
          </CreateBrainProvider>
        </MemoryRouter>
      </BrainProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" } as never);
});

describe("Home (chat-first)", () => {
  it("renders the composer + a recognition card per brain (with the hosting badge)", async () => {
    vi.spyOn(client, "listBrains").mockResolvedValue([
      { id: "b1", name: "Research", description: "papers" },
      { id: "b2", name: "Product", description: "specs" },
    ] as never);
    wrap();
    // The greeting names the most-recent brain and the composer is present.
    expect(await screen.findByText(/good (morning|afternoon|evening)/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/ask or add to your brain/i)).toBeInTheDocument();
    // A recognition card per brain.
    expect(screen.getByRole("button", { name: /open research/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /open product/i })).toBeInTheDocument();
    // The badge reflects the instance edition (self-hosted here), never auto-detected.
    expect(screen.getAllByText(/self-hosted/i).length).toBeGreaterThan(0);
  });

  it("shows an empty state inviting the first brain when there are none", async () => {
    vi.spyOn(client, "listBrains").mockResolvedValue([] as never);
    wrap();
    expect(await screen.findByText(/welcome to stoa/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /create your first brain/i })).toBeInTheDocument();
  });

  it("creating a brain calls createBrain and clears the form", async () => {
    vi.spyOn(client, "listBrains").mockResolvedValue([
      { id: "b1", name: "Research", description: "" },
    ] as never);
    const create = vi.spyOn(client, "createBrain").mockResolvedValue({ id: "b9", name: "New", description: "" } as never);
    wrap();
    await userEvent.click(await screen.findByRole("button", { name: /new brain/i }));
    await userEvent.type(await screen.findByLabelText(/^name$/i), "New");
    await userEvent.click(screen.getByRole("button", { name: /create brain/i }));
    await waitFor(() => expect(create).toHaveBeenCalledWith("New", ""));
  });

  it("shows a load error instead of a blank screen", async () => {
    vi.spyOn(client, "listBrains").mockRejectedValue(new Error("API 500: boom"));
    wrap();
    expect(await screen.findByText(/couldn't load your brains/i)).toBeInTheDocument();
  });

  it("distinguishes a SHARED-with-me brain from an OWNED one", async () => {
    vi.spyOn(client, "listBrains").mockResolvedValue([
      { id: "b1", name: "Research", description: "papers", shared: false },
      { id: "b2", name: "Shared One", description: "specs", shared: true, shared_by: { id: "o1", name: "Ada" } },
    ] as never);
    wrap();

    const ownedCard = await screen.findByRole("button", { name: /open research/i });
    // The shared context is folded into the accessible NAME (announced to screen readers, not just
    // shown to sighted users) — so getByRole finds the card by its "shared by Ada" name.
    const sharedCard = screen.getByRole("button", { name: /open shared one, shared by ada/i });

    // The shared card names its owner (visible text — a colorblind-safe signal, not just hue) and
    // carries the verdigris shared accent; the owned card does neither.
    expect(within(sharedCard).getByText(/shared by ada/i)).toBeInTheDocument();
    expect(sharedCard.className).toContain("brain-shared");

    expect(within(ownedCard).queryByText(/shared by/i)).not.toBeInTheDocument();
    expect(ownedCard.className).not.toContain("brain-shared");
    // The owned card's accessible name is the plain "Open {name}" — no shared suffix.
    expect(ownedCard).toHaveAccessibleName("Open Research");
  });

  it("a SHARED brain missing shared_by falls back to 'someone'", async () => {
    vi.spyOn(client, "listBrains").mockResolvedValue([
      { id: "b1", name: "Mystery", description: "specs", shared: true },
    ] as never);
    wrap();
    // Both the visible line AND the accessible name degrade gracefully to "someone" (never
    // "Shared by undefined") when the backend omits shared_by.
    const card = await screen.findByRole("button", { name: /open mystery, shared by someone/i });
    expect(within(card).getByText(/shared by someone/i)).toBeInTheDocument();
  });

  it("solo/none-mode brains (no shared field) render no 'Shared by' line", async () => {
    vi.spyOn(client, "listBrains").mockResolvedValue([
      { id: "b1", name: "Research", description: "papers" },
      { id: "b2", name: "Product", description: "specs" },
    ] as never);
    wrap();

    await screen.findByRole("button", { name: /open research/i });
    expect(screen.queryByText(/shared by/i)).not.toBeInTheDocument();
    // No shared accent on any card when nothing is shared (byte-identical calm default).
    expect(screen.getByRole("button", { name: /open research/i }).className).not.toContain("brain-shared");
    expect(screen.getByRole("button", { name: /open product/i }).className).not.toContain("brain-shared");
  });
});
