import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThreadsSidebar } from "./ThreadsSidebar";
import * as client from "../../api/client";
import type { Conversation } from "../../api/types";

// Newest-first, as the endpoint returns them.
const CONVS: Conversation[] = [
  { id: "c2", title: "Pricing sign-off", updated_at: "2026-07-24T10:00:00Z" },
  { id: "c1", title: "Q3 launch plan", updated_at: "2026-07-23T09:00:00Z" },
];

function renderSidebar(over: Partial<Parameters<typeof ThreadsSidebar>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const props: Parameters<typeof ThreadsSidebar>[0] = {
    brainId: "b1",
    open: true,
    onOpenChange: vi.fn(),
    activeConversationId: null,
    onSelect: vi.fn(),
    onNewChat: vi.fn(),
    ...over,
  };
  render(
    <QueryClientProvider client={qc}>
      <ThreadsSidebar {...props} />
    </QueryClientProvider>,
  );
  return props;
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(client, "listConversations").mockResolvedValue(CONVS as never);
});

describe("ThreadsSidebar", () => {
  it("lists the brain's conversations (newest-first)", async () => {
    renderSidebar();
    expect(await screen.findByText("Pricing sign-off")).toBeInTheDocument();
    expect(screen.getByText("Q3 launch plan")).toBeInTheDocument();
    // Newest-first order preserved (as returned by the endpoint).
    const items = screen.getAllByTestId("thread-row");
    expect(items[0]).toHaveTextContent("Pricing sign-off");
    expect(items[1]).toHaveTextContent("Q3 launch plan");
  });

  it("shows an empty state when there are no threads", async () => {
    vi.spyOn(client, "listConversations").mockResolvedValue([] as never);
    renderSidebar();
    expect(await screen.findByText(/no conversations yet/i)).toBeInTheDocument();
  });

  it("'New chat' calls onNewChat and closes the sheet", async () => {
    const props = renderSidebar();
    await screen.findByText("Pricing sign-off");
    await userEvent.click(screen.getByRole("button", { name: /new (chat|thread)/i }));
    expect(props.onNewChat).toHaveBeenCalled();
    expect(props.onOpenChange).toHaveBeenCalledWith(false);
  });

  it("selecting a thread calls onSelect with its id and closes the sheet", async () => {
    const props = renderSidebar();
    await userEvent.click(await screen.findByText("Q3 launch plan"));
    expect(props.onSelect).toHaveBeenCalledWith("c1");
    expect(props.onOpenChange).toHaveBeenCalledWith(false);
  });

  it("marks the active thread as current", async () => {
    renderSidebar({ activeConversationId: "c2" });
    const rows = await screen.findAllByTestId("thread-row");
    // The active row is flagged for the styling + a11y (aria-current).
    const active = rows.find((r) => r.textContent?.includes("Pricing sign-off"));
    expect(active).toHaveAttribute("aria-current", "true");
  });

  it("delete asks to confirm, then calls deleteConversation and refetches", async () => {
    const del = vi.spyOn(client, "deleteConversation").mockResolvedValue(undefined as never);
    renderSidebar();
    await screen.findByText("Pricing sign-off");

    // Per-thread delete affordance (labelled with the thread title for a11y).
    await userEvent.click(screen.getByRole("button", { name: /delete .*pricing sign-off/i }));
    // Nothing deleted until confirmed.
    expect(del).not.toHaveBeenCalled();

    // Confirm.
    await userEvent.click(await screen.findByRole("button", { name: /^delete$/i }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("c2"));
    // The list refetches after a delete.
    await waitFor(() => expect(client.listConversations).toHaveBeenCalledTimes(2));
  });

  it("cancelling the delete confirm does NOT call deleteConversation", async () => {
    const del = vi.spyOn(client, "deleteConversation").mockResolvedValue(undefined as never);
    renderSidebar();
    await screen.findByText("Q3 launch plan");
    await userEvent.click(screen.getByRole("button", { name: /delete .*q3 launch plan/i }));
    await userEvent.click(await screen.findByRole("button", { name: /keep|cancel/i }));
    expect(del).not.toHaveBeenCalled();
  });
});
