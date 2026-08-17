import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { CreateBrainDialog } from "./CreateBrainDialog";
import * as client from "@/api/client";

function wrap() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BrainProvider>
        <MemoryRouter>
          <CreateBrainDialog open onOpenChange={() => {}} />
        </MemoryRouter>
      </BrainProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => vi.restoreAllMocks());

describe("CreateBrainDialog", () => {
  it("marks the description OPTIONAL in the field heading (not just a hint)", () => {
    wrap();
    // The Description label carries an explicit "(optional)" marker.
    const label = screen.getByText("Description").closest("label")!;
    expect(label).toHaveTextContent(/optional/i);
  });

  it("copy does NOT over-promise auto-generation (stoa doesn't auto-generate descriptions today)", () => {
    wrap();
    const body = document.body.textContent ?? "";
    // Honest copy: it helps understanding + can be added later. Must NOT claim stoa writes it for you.
    expect(body).toMatch(/leave it blank|add one anytime/i);
    expect(body).not.toMatch(/generates? a description as you use it/i);
  });

  it("creates a brain with name + description and does not require a description", async () => {
    const create = vi.spyOn(client, "createBrain").mockResolvedValue({ id: "b9", name: "Ops", description: "" } as never);
    const user = userEvent.setup();
    wrap();
    // The Create button is disabled until a name is entered (description optional).
    const createBtn = screen.getByRole("button", { name: /create brain/i });
    expect(createBtn).toBeDisabled();
    await user.type(screen.getByLabelText(/^name$/i), "Ops");
    await waitFor(() => expect(createBtn).toBeEnabled());
    await user.click(createBtn);
    expect(create).toHaveBeenCalledWith("Ops", "");
  });
});
