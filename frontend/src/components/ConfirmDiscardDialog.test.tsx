import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConfirmDiscardDialog } from "./ConfirmDiscardDialog";

describe("ConfirmDiscardDialog", () => {
  it("shows the filename and counts when provided, and confirms", async () => {
    const onConfirm = vi.fn();
    render(<ConfirmDiscardDialog open title="deck.pptx" entityCount={12} claimCount={30}
      onConfirm={onConfirm} onCancel={vi.fn()} />);
    expect(screen.getByText(/deck\.pptx/)).toBeInTheDocument();
    expect(screen.getByText(/12/)).toBeInTheDocument();
    expect(screen.getByText(/30/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /discard/i }));
    expect(onConfirm).toHaveBeenCalled();
  });

  it("omits counts when not provided and cancels", async () => {
    const onCancel = vi.fn();
    render(<ConfirmDiscardDialog open title="notes.txt" onConfirm={vi.fn()} onCancel={onCancel} />);
    expect(screen.getByText(/notes\.txt/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /keep/i }));
    expect(onCancel).toHaveBeenCalled();
  });
});
