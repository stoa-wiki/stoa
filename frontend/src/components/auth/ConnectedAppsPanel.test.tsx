import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConnectedAppsPanel } from "./ConnectedAppsPanel";
import * as client from "@/api/client";

beforeEach(() => vi.restoreAllMocks());

const app = (over: Partial<client.ConnectedApp> = {}): client.ConnectedApp => ({
  client_id: "c1",
  client_name: "ChatGPT",
  scope: "read",
  granted_at: "2026-07-10T00:00:00+00:00",
  ...over,
});

describe("ConnectedAppsPanel", () => {
  it("renders each connected app's name and scope", async () => {
    vi.spyOn(client, "listConnectedApps").mockResolvedValue([
      app({ client_id: "c1", client_name: "ChatGPT", scope: "read" }),
      app({ client_id: "c2", client_name: "Claude.ai", scope: "write" }),
    ]);
    render(<ConnectedAppsPanel />);
    await waitFor(() => expect(client.listConnectedApps).toHaveBeenCalled());
    expect(await screen.findByText("ChatGPT")).toBeInTheDocument();
    expect(screen.getByText("Claude.ai")).toBeInTheDocument();
  });

  it("shows an empty state when there are no connected apps", async () => {
    vi.spyOn(client, "listConnectedApps").mockResolvedValue([]);
    render(<ConnectedAppsPanel />);
    expect(await screen.findByText(/no connected apps/i)).toBeInTheDocument();
  });

  it("disconnecting an app DELETEs it (by client_id) and refetches the list", async () => {
    const list = vi.spyOn(client, "listConnectedApps")
      .mockResolvedValueOnce([app({ client_id: "c9", client_name: "ChatGPT" })])
      .mockResolvedValueOnce([]);
    const disconnect = vi.spyOn(client, "disconnectApp").mockResolvedValue({ ok: true });

    render(<ConnectedAppsPanel />);
    expect(await screen.findByText("ChatGPT")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /disconnect/i }));
    // Confirm dialog → click the destructive confirm.
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: /disconnect/i }));

    await waitFor(() => expect(disconnect).toHaveBeenCalledWith("c9"));
    // Refetched after the delete (initial load + post-disconnect refresh).
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getByText(/no connected apps/i)).toBeInTheDocument());
  });

  it("renders a malicious client_name as inert TEXT, not live HTML (confused-deputy/XSS guard)", async () => {
    const evil = '<img src=x onerror="alert(1)">';
    vi.spyOn(client, "listConnectedApps").mockResolvedValue([app({ client_name: evil })]);
    const { container } = render(<ConnectedAppsPanel />);
    expect(await screen.findByText(evil)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });
});
