import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ShareBrain } from "./ShareBrain";
import * as api from "../../api/auth";

beforeEach(() => {
  vi.restoreAllMocks();
  // ShareBrain loads both grant lists on mount; default the group list to empty so tests that don't
  // care about groups don't hit an unmocked request (each group test overrides this as needed).
  vi.spyOn(api, "listGroupGrants").mockResolvedValue([]);
  // ShareBrain reads /auth/config to learn whether this deployment configured groups. Default the
  // capability ON so the group tests below exercise the section; the no-groups case sets it false.
  vi.spyOn(api, "getAuthConfig").mockResolvedValue({
    auth_enabled: true, mode: "oidc", group_sharing: true,
  });
});

describe("ShareBrain", () => {
  it("lists grants and adds one by email", async () => {
    vi.spyOn(api, "listGrants").mockResolvedValue([
      { identity_id: "i1", role: "read", display_name: "", email: "" },
    ]);
    const add = vi.spyOn(api, "addGrant").mockResolvedValue({ ok: true });
    render(<ShareBrain brainId="b1" />);
    await waitFor(() => expect(api.listGrants).toHaveBeenCalledWith("b1"));
    await userEvent.type(screen.getByPlaceholderText(/teammate email/i), "friend@x.io");
    await userEvent.click(screen.getByRole("button", { name: /share/i }));
    expect(add).toHaveBeenCalledWith("b1", "friend@x.io", "read");
  });

  it("renders a human tag (name/email), not the raw UUID", async () => {
    vi.spyOn(api, "listGrants").mockResolvedValue([
      { identity_id: "11111111-2222-3333-4444-555555555555", role: "read",
        display_name: "Reader Person", email: "reader@x.io" },
      { identity_id: "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", role: "write",
        display_name: "", email: "writer@x.io" },
    ]);
    render(<ShareBrain brainId="b1" />);
    // name wins when present; email is the fallback; the bare UUID must NOT be shown.
    expect(await screen.findByText("Reader Person")).toBeInTheDocument();
    expect(screen.getByText("writer@x.io")).toBeInTheDocument();
    expect(screen.queryByText(/11111111-2222/)).not.toBeInTheDocument();
  });

  it("surfaces that write access also lets a collaborator fork the brain", async () => {
    vi.spyOn(api, "listGrants").mockResolvedValue([]);
    render(<ShareBrain brainId="b1" />);
    // Transparency line so an owner understands the implication of granting WRITE (copy = fork).
    expect(
      await screen.findByText(/write access also lets a collaborator copy \(fork\) this brain/i),
    ).toBeInTheDocument();
  });

  it("prompts for confirmation (with the cascade note) before revoking", async () => {
    vi.spyOn(api, "listGrants").mockResolvedValue([
      { identity_id: "i9", role: "read", display_name: "Reader Person", email: "reader@x.io" },
    ]);
    const remove = vi.spyOn(api, "removeGrant").mockResolvedValue({ ok: true });
    render(<ShareBrain brainId="b1" />);
    expect(await screen.findByText("Reader Person")).toBeInTheDocument();

    // clicking the X must NOT call removeGrant immediately — it opens a confirm dialog first.
    await userEvent.click(screen.getByRole("button", { name: /remove reader person/i }));
    expect(remove).not.toHaveBeenCalled();

    const dialog = await screen.findByRole("dialog");
    // the cascade note is present so the owner understands the full blast radius
    expect(within(dialog).getByText(/disables the tokens they used to reach this brain/i)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: /remove access/i }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("b1", "i9"));
  });

  // ── Share with a group ──────────────────────────────────────────────────────────────────────
  describe("group sharing", () => {
    // Gate on the deployment CAPABILITY (/auth/config `group_sharing`): the whole group section (and
    // its listGroupGrants fetch) appears ONLY when a provider configured groups. An everyday
    // self-hoster with auth on but no groups never sees a confusing group control.
    it("hides the group section entirely (and skips the list fetch) when no groups are configured", async () => {
      vi.spyOn(api, "getAuthConfig").mockResolvedValue({
        auth_enabled: true, mode: "oidc", group_sharing: false,
      });
      vi.spyOn(api, "listGrants").mockResolvedValue([]);
      render(<ShareBrain brainId="b1" isOwner />);
      // People sharing is ALWAYS shown (byte-identical everyday UX)…
      expect(await screen.findByPlaceholderText(/teammate email/i)).toBeInTheDocument();
      // …and once /auth/config has resolved, the group section stays hidden and its list is never fetched.
      await waitFor(() => expect(api.getAuthConfig).toHaveBeenCalled());
      expect(screen.queryByText(/share with a group/i)).not.toBeInTheDocument();
      expect(screen.queryByPlaceholderText(/group name/i)).not.toBeInTheDocument();
      expect(api.listGroupGrants).not.toHaveBeenCalled();
    });

    it("shows the group section AND fetches the group list when groups are configured", async () => {
      vi.spyOn(api, "getAuthConfig").mockResolvedValue({
        auth_enabled: true, mode: "oidc", group_sharing: true,
      });
      vi.spyOn(api, "listGrants").mockResolvedValue([]);
      render(<ShareBrain brainId="b1" isOwner />);
      expect(await screen.findByText(/share with a group/i)).toBeInTheDocument();
      await waitFor(() => expect(api.listGroupGrants).toHaveBeenCalledWith("b1"));
    });

    it("explains group-membership semantics (membership from login; leaving removes access)", async () => {
      vi.spyOn(api, "listGrants").mockResolvedValue([]);
      render(<ShareBrain brainId="b1" isOwner />);
      expect(await screen.findByText(/share with a group/i)).toBeInTheDocument();
      expect(
        screen.getByText(/updates the next time they sign in/i),
      ).toBeInTheDocument();
      expect(screen.getByText(/if someone leaves the group, they lose access/i)).toBeInTheDocument();
    });

    it("lists existing group grants (name + role), visible to a write-collaborator", async () => {
      vi.spyOn(api, "listGrants").mockResolvedValue([]);
      vi.spyOn(api, "listGroupGrants").mockResolvedValue([
        { group_name: "partner-org", role: "write" },
      ]);
      // Even a non-owner (isOwner defaults false) sees the list — GET is write-visible server-side.
      render(<ShareBrain brainId="b1" />);
      await waitFor(() => expect(api.listGroupGrants).toHaveBeenCalledWith("b1"));
      expect(await screen.findByText("partner-org")).toBeInTheDocument();
      expect(screen.getByText("write")).toBeInTheDocument();
    });

    it("owner can share a brain with a group by name", async () => {
      vi.spyOn(api, "listGrants").mockResolvedValue([]);
      const add = vi.spyOn(api, "addGroupGrant").mockResolvedValue({ ok: true });
      render(<ShareBrain brainId="b1" isOwner />);
      const groupInput = await screen.findByPlaceholderText(/group name/i);
      await userEvent.type(groupInput, "partner-org");
      // Scope to the group add row (two "Share" buttons exist — people + group).
      const row = groupInput.closest("div") as HTMLElement;
      await userEvent.click(within(row).getByRole("button", { name: /share/i }));
      expect(add).toHaveBeenCalledWith("b1", "partner-org", "read");
    });

    it("hides the group add + remove controls for a non-owner (no dangling 403 button)", async () => {
      vi.spyOn(api, "listGrants").mockResolvedValue([]);
      vi.spyOn(api, "listGroupGrants").mockResolvedValue([
        { group_name: "partner-org", role: "read" },
      ]);
      render(<ShareBrain brainId="b1" isOwner={false} />);
      // The group list still renders (write-visible)…
      expect(await screen.findByText("partner-org")).toBeInTheDocument();
      // …but the owner-only add row + per-row remove are absent.
      expect(screen.queryByPlaceholderText(/group name/i)).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /remove group partner-org/i })).not.toBeInTheDocument();
    });

    it("prompts for confirmation before removing a group grant (owner)", async () => {
      vi.spyOn(api, "listGrants").mockResolvedValue([]);
      vi.spyOn(api, "listGroupGrants").mockResolvedValue([
        { group_name: "partner-org", role: "write" },
      ]);
      const remove = vi.spyOn(api, "removeGroupGrant").mockResolvedValue({ ok: true });
      render(<ShareBrain brainId="b1" isOwner />);
      expect(await screen.findByText("partner-org")).toBeInTheDocument();

      // clicking the X opens a confirm first — it must NOT remove immediately.
      await userEvent.click(screen.getByRole("button", { name: /remove group partner-org/i }));
      expect(remove).not.toHaveBeenCalled();

      const dialog = await screen.findByRole("dialog");
      // group model: access is re-checked from login, so removal cuts the whole group on next request.
      expect(within(dialog).getByText(/next time they make a request/i)).toBeInTheDocument();
      await userEvent.click(within(dialog).getByRole("button", { name: /remove access/i }));
      await waitFor(() => expect(remove).toHaveBeenCalledWith("b1", "partner-org"));
    });
  });
});
