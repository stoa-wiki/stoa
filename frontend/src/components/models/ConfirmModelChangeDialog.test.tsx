import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConfirmModelChangeDialog } from "./ConfirmModelChangeDialog";

const CHANGES = [
  { stage: "chat", from: "opus-4-8", to: "sonnet-4-6" },
  { stage: "extract", from: "haiku", to: "opus" },
];

describe("ConfirmModelChangeDialog", () => {
  it("renders one line per change with from → to", () => {
    render(
      <ConfirmModelChangeDialog
        open
        changes={CHANGES}
        onConfirm={() => {}}
        onOpenChange={() => {}}
      />,
    );
    expect(screen.getByText(/chat/i)).toBeInTheDocument();
    expect(screen.getByText(/opus-4-8/)).toBeInTheDocument();
    expect(screen.getByText(/sonnet-4-6/)).toBeInTheDocument();
    expect(screen.getByText(/extract/i)).toBeInTheDocument();
  });

  it("shows the embedder warning only when embedderWarning is set", () => {
    const { rerender } = render(
      <ConfirmModelChangeDialog
        open
        changes={CHANGES}
        onConfirm={() => {}}
        onOpenChange={() => {}}
      />,
    );
    expect(screen.queryByText(/re-embed/i)).not.toBeInTheDocument();

    rerender(
      <ConfirmModelChangeDialog
        open
        changes={CHANGES}
        embedderWarning
        onConfirm={() => {}}
        onOpenChange={() => {}}
      />,
    );
    expect(screen.getByText(/embedder won.t change/i)).toBeInTheDocument();
    expect(screen.getByText(/re-embed/i)).toBeInTheDocument();
  });

  it("Apply calls onConfirm", async () => {
    const onConfirm = vi.fn();
    render(
      <ConfirmModelChangeDialog
        open
        changes={CHANGES}
        onConfirm={onConfirm}
        onOpenChange={() => {}}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /apply/i }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("Cancel triggers onOpenChange(false)", async () => {
    const onOpenChange = vi.fn();
    render(
      <ConfirmModelChangeDialog
        open
        changes={CHANGES}
        onConfirm={() => {}}
        onOpenChange={onOpenChange}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /cancel/i }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("renders gracefully with no changes", () => {
    render(
      <ConfirmModelChangeDialog
        open
        changes={[]}
        onConfirm={() => {}}
        onOpenChange={() => {}}
      />,
    );
    // still renders the dialog title; no crash
    expect(screen.getByText(/apply model changes/i)).toBeInTheDocument();
  });

  // --- validation gating ---

  it("with a validator, Apply is disabled until validation passes", async () => {
    const validate = vi.fn().mockResolvedValue({ ok: true, message: "Connected — reachable." });
    const onConfirm = vi.fn();
    render(
      <ConfirmModelChangeDialog
        open changes={CHANGES} validate={validate}
        onConfirm={onConfirm} onOpenChange={() => {}}
      />,
    );
    // Apply starts disabled while the check runs.
    expect(screen.getByRole("button", { name: /apply/i })).toBeDisabled();
    // After a successful check it enables + shows the message.
    await waitFor(() => expect(validate).toHaveBeenCalled());
    expect(await screen.findByText(/reachable/i)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: /apply/i })).not.toBeDisabled());
    await userEvent.click(screen.getByRole("button", { name: /apply/i }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("keeps Apply disabled when validation fails, showing the friendly message", async () => {
    const validate = vi.fn().mockResolvedValue({ ok: false, message: "OpenAI key rejected." });
    const onConfirm = vi.fn();
    render(
      <ConfirmModelChangeDialog
        open changes={CHANGES} validate={validate}
        onConfirm={onConfirm} onOpenChange={() => {}}
      />,
    );
    expect(await screen.findByText(/openai key rejected/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /apply/i })).toBeDisabled();
    // Clicking the disabled Apply does nothing.
    await userEvent.click(screen.getByRole("button", { name: /apply/i }));
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("surfaces a friendly message when the validator throws", async () => {
    const validate = vi.fn().mockRejectedValue(new Error("network"));
    render(
      <ConfirmModelChangeDialog
        open changes={CHANGES} validate={validate}
        onConfirm={() => {}} onOpenChange={() => {}}
      />,
    );
    expect(await screen.findByText(/couldn.t verify/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /apply/i })).toBeDisabled();
  });
});
