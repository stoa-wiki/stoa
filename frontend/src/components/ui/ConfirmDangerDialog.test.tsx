import { describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConfirmDangerDialog } from "./ConfirmDangerDialog";

// The reusable type-to-confirm gate. These lock the generic contract (independent of any one
// caller): armed only on an exact (trimmed) phrase match, Cancel dismisses, pending disables,
// inline error renders. SettingsTab.test.tsx covers the wired delete-a-brain flow end to end.

function Harness({
  confirmPhrase = "delete me", pending = false, error = null as string | null,
}: { confirmPhrase?: string; pending?: boolean; error?: string | null } = {}) {
  const onConfirm = vi.fn();
  const onOpenChange = vi.fn();
  render(
    <ConfirmDangerDialog
      open
      onOpenChange={onOpenChange}
      title="Are you sure?"
      confirmPhrase={confirmPhrase}
      confirmLabel="Confirm"
      pending={pending}
      error={error}
      onConfirm={onConfirm}
    >
      <p>Blast radius copy.</p>
    </ConfirmDangerDialog>,
  );
  return { onConfirm, onOpenChange };
}

describe("ConfirmDangerDialog", () => {
  it("renders the title + blast-radius body", () => {
    Harness();
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/are you sure\?/i)).toBeInTheDocument();
    expect(within(dialog).getByText(/blast radius copy/i)).toBeInTheDocument();
  });

  it("keeps Confirm disabled until the typed text exactly matches (trimmed)", async () => {
    const { onConfirm } = Harness({ confirmPhrase: "delete me" });
    const dialog = screen.getByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: /confirm/i });
    const input = within(dialog).getByRole("textbox");

    expect(confirm).toBeDisabled();
    await userEvent.type(input, "delete");
    expect(confirm).toBeDisabled();
    await userEvent.type(input, " me");
    expect(confirm).not.toBeDisabled();

    await userEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("Cancel requests close and does not confirm", async () => {
    const { onConfirm, onOpenChange } = Harness();
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /cancel/i }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("pending disables Confirm even when the phrase matches, and shows a spinner-safe state", async () => {
    Harness({ confirmPhrase: "x", pending: true });
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox"), "x");
    expect(within(dialog).getByRole("button", { name: /confirm/i })).toBeDisabled();
  });

  it("renders an inline error when provided (dialog stays open)", () => {
    Harness({ error: "Something went wrong." });
    expect(within(screen.getByRole("dialog")).getByText(/something went wrong/i)).toBeInTheDocument();
  });
});
