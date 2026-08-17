import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ReembedDialog } from "./ReembedDialog";
import * as client from "../../api/client";

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

beforeEach(() => vi.restoreAllMocks());

describe("ReembedDialog", () => {
  const brain = { id: "b1", name: "Research", sources: 42 };

  it("spells out scale, cost, safety, and why — in plain language", () => {
    wrap(<ReembedDialog open brain={brain} targetModel="ollama/bge-m3" onOpenChange={() => {}} />);
    expect(screen.getByText(/42/)).toBeInTheDocument();          // scale (document count)
    expect(screen.getByText(/background/i)).toBeInTheDocument();  // cost/time
    expect(screen.getByText(/keeps working/i)).toBeInTheDocument();   // safety
    expect(screen.getByText(/nothing changes/i)).toBeInTheDocument();
  });

  it("fires the re-embed job on confirm", async () => {
    const spy = vi.spyOn(client, "reembedBrain").mockResolvedValue({ job_id: "j1" });
    wrap(<ReembedDialog open brain={brain} targetModel="ollama/bge-m3" onOpenChange={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: /^re-embed$/i }));
    expect(spy).toHaveBeenCalledWith("b1", "ollama/bge-m3");
  });

  it("surfaces an error if the job fails to start", async () => {
    vi.spyOn(client, "reembedBrain").mockRejectedValue(new Error("boom"));
    wrap(<ReembedDialog open brain={brain} targetModel="ollama/bge-m3" onOpenChange={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: /^re-embed$/i }));
    expect(await screen.findByText(/couldn.t start|failed/i)).toBeInTheDocument();
  });
});
