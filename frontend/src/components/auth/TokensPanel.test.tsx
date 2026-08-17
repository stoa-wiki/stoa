import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TokensPanel } from "./TokensPanel";
import * as auth from "../../api/auth";
import * as client from "../../api/client";

beforeEach(() => {
  vi.restoreAllMocks();
  // jsdom has no clipboard by default — provide a spy-able writeText.
  Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
});

const row = (over: Partial<auth.TokenRow> = {}): auth.TokenRow => ({
  id: "t1", name: "my cli", last4: "9JI4", scope: "read",
  created_at: "2026-07-09T00:00:00+00:00", ...over,
});

describe("TokensPanel", () => {
  it("renders each token as name / last4 / scope", async () => {
    vi.spyOn(auth, "listTokens").mockResolvedValue([row({ id: "t1", name: "laptop", last4: "AB12", scope: "write" })]);
    vi.spyOn(client, "listBrains").mockResolvedValue([]);
    render(<TokensPanel />);
    await waitFor(() => expect(auth.listTokens).toHaveBeenCalled());
    expect(await screen.findByText(/laptop/)).toBeInTheDocument();
    // last4 + scope render in the row's detail span (write also appears in the scope <option>,
    // so match the row's combined "…AB12 · write" text rather than a bare /write/).
    expect(screen.getByText(/…AB12 · write/)).toBeInTheDocument();
  });

  it("mints with the chosen scope and reveals the raw token once with a Copy button", async () => {
    vi.spyOn(auth, "listTokens").mockResolvedValue([]);
    vi.spyOn(client, "listBrains").mockResolvedValue([]);
    const create = vi.spyOn(auth, "createToken").mockResolvedValue({
      id: "new1", token: "stoa_pat_SECRET_RAW", last4: "_RAW", scope: "write",
    });
    render(<TokensPanel />);
    await waitFor(() => expect(auth.listTokens).toHaveBeenCalled());

    await userEvent.type(screen.getByPlaceholderText(/name/i), "agent key");
    // scope selector → choose write (native <select>, on-brand w/ ShareBrain).
    // Exact label so it doesn't also match "Brain scope".
    await userEvent.selectOptions(screen.getByLabelText("Scope"), "write");
    await userEvent.click(screen.getByRole("button", { name: /mint/i }));

    expect(create).toHaveBeenCalledWith("agent key", "write", null, null);

    // raw token shown exactly once, with a warning + Copy button. Scope to the reveal alert —
    // the "connect a client" block also has Copy buttons for the endpoints.
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(/stoa_pat_SECRET_RAW/)).toBeInTheDocument();
    expect(within(alert).getByText(/shown once|copy now/i)).toBeInTheDocument();

    await userEvent.click(within(alert).getByRole("button", { name: /copy/i }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("stoa_pat_SECRET_RAW");
  });

  it("revokes a token behind a confirm", async () => {
    vi.spyOn(auth, "listTokens").mockResolvedValue([row({ id: "t9", name: "old" })]);
    vi.spyOn(client, "listBrains").mockResolvedValue([]);
    const revoke = vi.spyOn(auth, "revokeToken").mockResolvedValue({ ok: true });
    render(<TokensPanel />);
    expect(await screen.findByText(/old/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /revoke/i }));
    // confirm dialog → click the destructive confirm
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: /revoke/i }));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("t9"));
  });

  it("shows the access-ceiling note by the scope control", async () => {
    // Role info isn't available on the brain list, so the honest-minimal version surfaces the note
    // (a token can't grant more access than you have) and the backend 403 enforces the ceiling.
    vi.spyOn(auth, "listTokens").mockResolvedValue([]);
    vi.spyOn(client, "listBrains").mockResolvedValue([]);
    render(<TokensPanel />);
    await waitFor(() => expect(auth.listTokens).toHaveBeenCalled());
    expect(screen.getByText(/can’t grant more access than you have/i)).toBeInTheDocument();
  });

  it("surfaces the access-ceiling reason when the server rejects an over-scoped mint", async () => {
    vi.spyOn(auth, "listTokens").mockResolvedValue([]);
    vi.spyOn(client, "listBrains").mockResolvedValue([]);
    vi.spyOn(auth, "createToken").mockRejectedValue(
      new Error("API 403: a token cannot grant more access than you have on this brain"));
    render(<TokensPanel />);
    await waitFor(() => expect(auth.listTokens).toHaveBeenCalled());
    await userEvent.type(screen.getByPlaceholderText(/name/i), "esc");
    await userEvent.selectOptions(screen.getByLabelText("Scope"), "write");
    await userEvent.click(screen.getByRole("button", { name: /mint/i }));
    // the actionable ceiling message, not a generic retry
    expect(await screen.findByText(/can’t grant more access than you have on that brain/i)).toBeInTheDocument();
  });

  it("renames a token inline", async () => {
    vi.spyOn(auth, "listTokens").mockResolvedValue([row({ id: "t5", name: "before" })]);
    vi.spyOn(client, "listBrains").mockResolvedValue([]);
    const rename = vi.spyOn(auth, "renameToken").mockResolvedValue(row({ id: "t5", name: "after" }));
    render(<TokensPanel />);
    expect(await screen.findByText(/before/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /rename/i }));
    const editor = screen.getByDisplayValue("before");
    await userEvent.clear(editor);
    await userEvent.type(editor, "after");
    await userEvent.click(screen.getByRole("button", { name: /save/i }));
    await waitFor(() => expect(rename).toHaveBeenCalledWith("t5", "after"));
  });
});
