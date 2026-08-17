import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, waitFor, within } from "storybook/test";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ThreadsSidebar } from "./ThreadsSidebar";
import type { Conversation } from "../../api/types";

/**
 * Views → Brain → ThreadsSidebar. The chat-history drawer: a modern ChatGPT/Claude-style
 * sidebar of the brain's saved conversations, newest-first — start a fresh one, open one to
 * continue it, delete one (behind a confirm). It reuses the shared Sheet drawer + tokens, so what
 * you review here can't drift from the real chat surface.
 *
 * Each story stubs `window.fetch` (via `parameters.api`) so the sidebar drives its REAL
 * listConversations flow with no backend. The Sheet renders into a portal — `within(document.body)`
 * reaches it in the play. Flip the Storybook theme toggle to review Paper (light) + dark.
 */

const CONVERSATIONS: Conversation[] = [
  { id: "c4", title: "Pricing sign-off — who owns it?", updated_at: new Date().toISOString() },
  { id: "c3", title: "Q3 launch plan", updated_at: new Date(Date.now() - 2 * 86_400_000).toISOString() },
  { id: "c2", title: "Onboarding rewrite notes", updated_at: new Date(Date.now() - 9 * 86_400_000).toISOString() },
  { id: "c1", title: "Competitor teardown: retrieval quality", updated_at: new Date(Date.now() - 40 * 86_400_000).toISOString() },
];

type ApiParam = { conversations?: Conversation[] };
function installFetchStub(api: ApiParam) {
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  window.fetch = (async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.includes("/auth/csrf")) return json({ csrf: "" });
    if (url.includes("/conversations")) return json(api.conversations ?? []);
    return json({});
  }) as typeof window.fetch;
}

const meta = {
  title: "Views/Brain/ThreadsSidebar",
  component: ThreadsSidebar,
  parameters: { layout: "fullscreen" },
  args: {
    brainId: "b1",
    open: true,
    onOpenChange: () => {},
    activeConversationId: "c3",
    onSelect: () => {},
    onNewChat: () => {},
  },
  decorators: [
    (Story, ctx) => {
      installFetchStub((ctx.parameters.api ?? {}) as ApiParam);
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
      return (
        <QueryClientProvider client={qc}>
          <Story />
        </QueryClientProvider>
      );
    },
  ],
} satisfies Meta<typeof ThreadsSidebar>;
export default meta;
type Story = StoryObj<typeof meta>;

// Populated — several threads, one marked active (current).
export const Populated: Story = {
  parameters: { api: { conversations: CONVERSATIONS } satisfies ApiParam },
  play: async () => {
    const body = within(document.body);
    await waitFor(() => expect(body.getByText("Q3 launch plan")).toBeInTheDocument());
  },
};

// Empty — no conversations yet; the calm "start one" hint.
export const Empty: Story = {
  parameters: { api: { conversations: [] } satisfies ApiParam },
  args: { activeConversationId: null },
  play: async () => {
    const body = within(document.body);
    await waitFor(() => expect(body.getByText(/no conversations yet/i)).toBeInTheDocument());
  },
};
