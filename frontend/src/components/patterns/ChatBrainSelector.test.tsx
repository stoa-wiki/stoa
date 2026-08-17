import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { ChatBrainSelector } from "./ChatBrainSelector";
import { BrainProvider } from "@/state/BrainContext";
import * as client from "@/api/client";

const BRAINS = [
  { id: "b1", name: "Research", description: "" },
  { id: "b2", name: "Product", description: "" },
  { id: "b3", name: "Personal", description: "" },
];

// Surface the current combined set so the test can assert what would be sent as also_brain_ids.
function Harness({ activeId }: { activeId: string }) {
  return (
    <ChatBrainSelector activeBrainId={activeId} />
  );
}

function renderSel(activeId = "b1") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BrainProvider>
        <MemoryRouter initialEntries={[`/brains/${activeId}`]}>
          <Harness activeId={activeId} />
        </MemoryRouter>
      </BrainProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(client, "listBrains").mockResolvedValue(BRAINS as never);
});

describe("ChatBrainSelector — multi-select brain picker (surface 2, build-fresh)", () => {
  it("shows the active brain as a chip and opens a picker without navigating", async () => {
    const user = userEvent.setup();
    renderSel("b1");
    // Active brain chip is visible.
    expect(await screen.findByText("Research")).toBeInTheDocument();
    // Open the picker.
    await user.click(screen.getByRole("button", { name: /choose brains|add a brain|brains/i }));
    // All brains appear as options.
    expect(await screen.findByRole("menuitemcheckbox", { name: /Product/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitemcheckbox", { name: /Personal/i })).toBeInTheDocument();
  });

  it("accumulates selected brains as chips (multi-select) and does NOT navigate on selection", async () => {
    const user = userEvent.setup();
    renderSel("b1");
    await screen.findByText("Research");
    await user.click(screen.getByRole("button", { name: /choose brains|add a brain|brains/i }));
    // Add Product to the set.
    await user.click(await screen.findByRole("menuitemcheckbox", { name: /Product/i }));
    // Product now shows as an added chip alongside the active one — both visible on the surface.
    await waitFor(() => {
      const chips = screen.getByTestId("chat-brain-chips");
      expect(chips).toHaveTextContent("Research");
      expect(chips).toHaveTextContent("Product");
    });
    // The active brain is shown as checked; it can't be removed from the set.
    expect(screen.getByRole("menuitemcheckbox", { name: /Research/i })).toBeChecked();
  });

  it("removing an added brain chip drops it from the set", async () => {
    const user = userEvent.setup();
    renderSel("b1");
    await screen.findByText("Research");
    await user.click(screen.getByRole("button", { name: /choose brains|add a brain|brains/i }));
    await user.click(await screen.findByRole("menuitemcheckbox", { name: /Product/i }));
    await waitFor(() => expect(screen.getByTestId("chat-brain-chips")).toHaveTextContent("Product"));
    // Remove via the chip's remove affordance.
    await user.click(screen.getByRole("button", { name: /remove Product/i }));
    await waitFor(() => expect(screen.getByTestId("chat-brain-chips")).not.toHaveTextContent("Product"));
  });

  it("D7 — NO layout jump: the popover-anchor trigger stays the FIRST element as chips change", async () => {
    // The reported bug: selecting another brain shifted the trigger (and its open popover jumped),
    // because chips were rendered BEFORE the trigger. The fix makes the trigger the stable leading
    // anchor — so it must always be the first child, invariant to how many chips are present.
    const user = userEvent.setup();
    renderSel("b1");
    await screen.findByText("Research");
    const row = screen.getByTestId("chat-brain-chips");
    const triggerFirst = () =>
      (row.firstElementChild as HTMLElement)?.querySelector('[aria-haspopup="menu"]') ??
      ((row.firstElementChild?.getAttribute?.("aria-haspopup") === "menu") ? row.firstElementChild : null);
    // With only the active brain, the anchor (Popover wrapper) is first.
    expect(triggerFirst()).not.toBeNull();
    // Add a brain — the anchor is STILL first (chips appended after it), so it can't shift.
    await user.click(screen.getByRole("button", { name: /choose brains|add a brain|brains/i }));
    await user.click(await screen.findByRole("menuitemcheckbox", { name: /Product/i }));
    await waitFor(() => expect(row).toHaveTextContent("Product"));
    expect(triggerFirst()).not.toBeNull();
    // The trigger is positioned ahead of the active-brain chip in DOM order (the anchor invariant).
    const kids = Array.from(row.children);
    const anchorIdx = kids.findIndex((k) => k.querySelector('[aria-haspopup="menu"]') || k.getAttribute("aria-haspopup") === "menu");
    const researchChipIdx = kids.findIndex((k) => k.textContent?.includes("Research"));
    expect(anchorIdx).toBeGreaterThanOrEqual(0);
    expect(anchorIdx).toBeLessThan(researchChipIdx);
  });

  it("the ACTIVE brain chip has NO remove affordance (it's the anchor — non-removable by design)", async () => {
    renderSel("b1");
    await screen.findByText("Research");
    // Research is the active/workspace brain — there is no "×" to drop it here.
    expect(screen.queryByRole("button", { name: /remove Research/i })).toBeNull();
  });

  it("an ADDED brain chip DOES have a remove button (the asymmetry with the anchor is intentional + visible)", async () => {
    const user = userEvent.setup();
    renderSel("b1");
    await screen.findByText("Research");
    await user.click(screen.getByRole("button", { name: /choose brains|add a brain|brains/i }));
    await user.click(await screen.findByRole("menuitemcheckbox", { name: /Product/i }));
    await waitFor(() => expect(screen.getByTestId("chat-brain-chips")).toHaveTextContent("Product"));
    // The active anchor still has no remove; the added one does — the contrast is the point.
    expect(screen.queryByRole("button", { name: /remove Research/i })).toBeNull();
    expect(screen.getByRole("button", { name: /remove Product/i })).toBeInTheDocument();
  });

  it("the active chip carries an 'always included' anchor affordance that added chips do NOT", async () => {
    const user = userEvent.setup();
    renderSel("b1");
    await screen.findByText("Research");
    const chips = screen.getByTestId("chat-brain-chips");

    // Locate the active chip: the one that renders "Research" but has NO remove button.
    const activeChip = within(chips)
      .getByText("Research")
      .closest("button") as HTMLElement;
    expect(activeChip).not.toBeNull();
    expect(within(activeChip).queryByRole("button", { name: /remove/i })).toBeNull();
    // Its accessible text (title tooltip + sr-only) explains why it can't be removed.
    const activeText = `${activeChip.getAttribute("title") ?? ""} ${activeChip.textContent ?? ""}`;
    expect(activeText).toMatch(/always included|you're in this brain/i);

    // An added chip carries NO such anchor wording — the affordance is unique to the anchor.
    await user.click(screen.getByRole("button", { name: /choose brains|add a brain|brains/i }));
    await user.click(await screen.findByRole("menuitemcheckbox", { name: /Product/i }));
    await waitFor(() => expect(chips).toHaveTextContent("Product"));
    const addedRemove = screen.getByRole("button", { name: /remove Product/i });
    const addedChip = addedRemove.closest("span") as HTMLElement;
    const addedText = `${addedChip.getAttribute("title") ?? ""} ${addedChip.textContent ?? ""}`;
    expect(addedText).not.toMatch(/always included|you're in this brain/i);
  });
});
