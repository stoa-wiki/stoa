import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { CreateBrainProvider } from "@/components/brain/CreateBrainProvider";
import { BrainSwitcher } from "./BrainSwitcher";
import * as client from "@/api/client";
import * as instanceApi from "@/api/instance";

function wrap(activeBrainId = "b1") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BrainProvider>
        <MemoryRouter>
          <CreateBrainProvider>
            <BrainSwitcher activeBrainId={activeBrainId} />
          </CreateBrainProvider>
        </MemoryRouter>
      </BrainProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" } as never);
  vi.spyOn(client, "listBrains").mockResolvedValue([
    { id: "b1", name: "Research", description: "" },
    { id: "b2", name: "Product", description: "" },
  ] as never);
});

describe("BrainSwitcher (+ Create new)", () => {
  it("lists brains and offers a '+ Create new' item that opens the create-brain popup", async () => {
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: /switch brain/i }));
    // The dropdown lists both brains + the create item.
    expect(await screen.findByRole("menuitem", { name: /create new brain/i })).toBeInTheDocument();
    // Clicking it opens the shared create-brain dialog.
    await user.click(screen.getByRole("menuitem", { name: /create new brain/i }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: /create a brain/i })).toBeInTheDocument());
  });
});
