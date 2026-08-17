import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThreadsList } from "./ThreadsList";
import * as client from "../../api/client";
import type { Conversation } from "../../api/types";

// The SHARED thread-list body — the single source of truth rendered by BOTH the docked rail
// (desktop) and the Sheet drawer (mobile). Tested directly here so the query / rows /
// active-highlight / delete-confirm / new-chat logic is verified ONCE, proving neither presentation
// forks it. The two presentations are then tested only for their chrome (rail: collapse + docked;
// drawer: self-close on select) — not the list internals again.

// Newest-first, as the endpoint returns them.
const CONVS: Conversation[] = [
  { id: "c2", title: "Pricing sign-off", updated_at: "2026-07-24T10:00:00Z" },
  { id: "c1", title: "Q3 launch plan", updated_at: "2026-07-23T09:00:00Z" },
];

function renderList(over: Partial<Parameters<typeof ThreadsList>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const props: Parameters<typeof ThreadsList>[0] = {
    brainId: "b1",
    activeConversationId: null,
    onSelect: vi.fn(),
    onNewChat: vi.fn(),
    ...over,
  };
  render(
    <QueryClientProvider client={qc}>
      <ThreadsList {...props} />
    </QueryClientProvider>,
  );
  return props;
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(client, "listConversations").mockResolvedValue(CONVS as never);
});

describe("ThreadsList (shared body)", () => {
  it("lists the brain's conversations (newest-first)", async () => {
    renderList();
    expect(await screen.findByText("Pricing sign-off")).toBeInTheDocument();
    const items = screen.getAllByTestId("thread-row");
    expect(items[0]).toHaveTextContent("Pricing sign-off");
    expect(items[1]).toHaveTextContent("Q3 launch plan");
  });

  it("shows an empty state when there are no threads", async () => {
    vi.spyOn(client, "listConversations").mockResolvedValue([] as never);
    renderList();
    expect(await screen.findByText(/no conversations yet/i)).toBeInTheDocument();
  });

  it("marks the active thread as current (aria-current)", async () => {
    renderList({ activeConversationId: "c2" });
    const rows = await screen.findAllByTestId("thread-row");
    const active = rows.find((r) => r.textContent?.includes("Pricing sign-off"));
    expect(active).toHaveAttribute("aria-current", "true");
  });

  it("selecting a thread calls onSelect with its id (and onNavigate when provided)", async () => {
    const onNavigate = vi.fn();
    const props = renderList({ onNavigate });
    await userEvent.click(await screen.findByText("Q3 launch plan"));
    expect(props.onSelect).toHaveBeenCalledWith("c1");
    // onNavigate fires so the mobile drawer can self-close.
    expect(onNavigate).toHaveBeenCalled();
  });

  it("does NOT require onNavigate — the docked rail omits it (no crash on select)", async () => {
    const props = renderList(); // no onNavigate
    await userEvent.click(await screen.findByText("Q3 launch plan"));
    expect(props.onSelect).toHaveBeenCalledWith("c1");
  });

  it("'New chat' calls onNewChat (and onNavigate when provided)", async () => {
    const onNavigate = vi.fn();
    const props = renderList({ onNavigate });
    await screen.findByText("Pricing sign-off");
    await userEvent.click(screen.getByRole("button", { name: /new chat/i }));
    expect(props.onNewChat).toHaveBeenCalled();
    expect(onNavigate).toHaveBeenCalled();
  });

  it("delete asks to confirm, then calls deleteConversation and refetches", async () => {
    const del = vi.spyOn(client, "deleteConversation").mockResolvedValue(undefined as never);
    renderList();
    await screen.findByText("Pricing sign-off");
    await userEvent.click(screen.getByRole("button", { name: /delete .*pricing sign-off/i }));
    // Nothing deleted until confirmed.
    expect(del).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole("button", { name: /^delete$/i }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("c2"));
    // The list refetches after a delete.
    await waitFor(() => expect(client.listConversations).toHaveBeenCalledTimes(2));
  });

  it("cancelling the delete confirm does NOT call deleteConversation", async () => {
    const del = vi.spyOn(client, "deleteConversation").mockResolvedValue(undefined as never);
    renderList();
    await screen.findByText("Q3 launch plan");
    await userEvent.click(screen.getByRole("button", { name: /delete .*q3 launch plan/i }));
    await userEvent.click(await screen.findByRole("button", { name: /keep|cancel/i }));
    expect(del).not.toHaveBeenCalled();
  });

  it("deleting the ACTIVE thread resets the surface (onNewChat) but does NOT self-close (onNavigate)", async () => {
    vi.spyOn(client, "deleteConversation").mockResolvedValue(undefined as never);
    const onNewChat = vi.fn();
    const onNavigate = vi.fn();
    renderList({ activeConversationId: "c2", onNewChat, onNavigate });
    await screen.findByText("Pricing sign-off");
    await userEvent.click(screen.getByRole("button", { name: /delete .*pricing sign-off/i }));
    await userEvent.click(await screen.findByRole("button", { name: /^delete$/i }));
    // Deleting the on-screen thread resets the chat surface…
    await waitFor(() => expect(onNewChat).toHaveBeenCalled());
    // …but a delete must NOT close the drawer (only an explicit select/new-chat does).
    expect(onNavigate).not.toHaveBeenCalled();
  });
});
