import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, act, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useLocation } from "react-router-dom";
import { BrainProvider } from "../../state/BrainContext";
import { InteractTab, AnswerBlock } from "./InteractTab";
import type { Brain, AskStreamHandlers, Citation, Conversation, SourceProvenance } from "../../api/types";
import * as client from "../../api/client";
import * as instanceApi from "../../api/instance";

const BRAIN: Brain = { id: "b1", name: "Research", description: "papers" };

// A tiny sibling that mirrors the router's current search string into the DOM, so a test can assert
// InteractTab's `?c=` URL lifecycle without a real address bar.
function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="loc-search">{loc.search}</div>;
}

// Build the onDone payload shape (the SSE `done` event), with sane defaults per field.
function done(over: Partial<Parameters<AskStreamHandlers["onDone"]>[0]> = {}) {
  return {
    citations: [] as Parameters<AskStreamHandlers["onDone"]>[0]["citations"],
    embedderNote: "",
    retrievalNote: "",
    sources: [],
    gapNote: "",
    trace: null,
    ...over,
  };
}

function renderTab(initialPath = "/brains/b1") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  // Expose `qc` alongside the render result so a test can spy on invalidateQueries (the history-list
  // refresh on ask-done). Existing callers ignore the return, so this is additive.
  return {
    qc,
    ...render(
      <QueryClientProvider client={qc}>
        <BrainProvider>
          <MemoryRouter initialEntries={[initialPath]}>
            <InteractTab brain={BRAIN} />
            <LocationProbe />
          </MemoryRouter>
        </BrainProvider>
      </QueryClientProvider>,
    ),
  };
}

beforeEach(() => {
  vi.restoreAllMocks();
  // The docked-rail collapse preference persists in localStorage — clear it so each test starts from
  // the default (expanded), never inheriting a prior test's collapse.
  localStorage.clear();
  vi.spyOn(client, "listAwaitingReview").mockResolvedValue([] as never);
  vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" } as never);
  vi.spyOn(client, "listBrains").mockResolvedValue([
    { id: "b1", name: "Research", description: "" },
    { id: "b2", name: "Product", description: "" },
  ] as never);
  // Threaded-by-default: every FIRST ask now auto-mints a conversation, so the whole suite
  // exercises the real threaded path (not an accidental single-turn fallback from an unmocked mint).
  // Individual tests override these when they need a specific id / pending mint / prior transcript.
  vi.spyOn(client, "createConversation").mockResolvedValue(
    { id: "cAuto", title: "", updated_at: "2026-07-24T12:00:00Z" } as never,
  );
  vi.spyOn(client, "listConversations").mockResolvedValue([] as never);
  vi.spyOn(client, "getConversationMessages").mockResolvedValue(
    { conversation: { id: "cAuto", title: "", updated_at: "2026-07-24T12:00:00Z" }, messages: [] } as never,
  );
});

describe("InteractTab", () => {
  it("shows the landing greeting + composer for the brain", async () => {
    renderTab();
    expect(await screen.findByRole("heading", { name: /ask research anything/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/ask or add to your brain/i)).toBeInTheDocument();
  });

  it("no starter-suggestion chips on the empty landing (removed)", async () => {
    renderTab();
    await screen.findByRole("heading", { name: /ask research anything/i });
    // The old chips ("Summarize what I know so far", "What are the open questions?", etc.) are gone.
    expect(screen.queryByRole("button", { name: /open questions/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /summarize what i know/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /what did we decide/i })).not.toBeInTheDocument();
  });

  it("streams tokens into the answer, then shows citations", async () => {
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("Alice joined ");
      h.onToken("in 2020 [1].");
      h.onDone(done({ citations: [{ n: 1, source_title: "notes.txt", ref: "chunk:x" }] }));
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "When did Alice join?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));

    // The streamed answer AND its citation both settle into the transcript. Re-query the CURRENT DOM
    // each poll (getBy inside waitFor) instead of holding a node from `await findByText(...)`: on
    // `done` the finished turn moves ATOMICALLY from the live answer slot into the `turns` list — a
    // DIFFERENT DOM node — and under CPU load that swap can detach a node captured by `await
    // findByText` before `.toBeInTheDocument()` runs (a stale-reference flake, not a missing element:
    // the text is always on screen, just re-keyed). getBy re-queries fresh, so it asserts on whatever
    // node is actually mounted, immune to the handoff timing.
    await vi.waitFor(() => {
      expect(screen.getByText(/Alice joined in 2020/)).toBeInTheDocument();
      expect(screen.getByText(/notes\.txt/)).toBeInTheDocument();
    });
    expect(client.askStream).toHaveBeenCalledWith("b1", "When did Alice join?", expect.anything(), expect.anything());
  });

  it("always requests the trace (transparency is free — computed on every ask)", async () => {
    const spy = vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A."); h.onDone(done());
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "q?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("A.");
    expect(spy.mock.calls[0][2]).toMatchObject({ includeTrace: true });
  });

  it("renders Sources as hotlinks to the source deep-link", async () => {
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("Answer [1].");
      h.onDone(done({
        citations: [{ n: 1, source_title: "memo.txt", ref: "chunk:x" }],
        sources: [{ n: [1], source_id: "s1", source_title: "memo.txt", brain_id: "b1",
                    stoa_url: "http://localhost:3000/brains/b1/sources/s1#passage-0" }],
      }));
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "q?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));

    // The Sources block renders a clickable "view in stoa" row for the source.
    const src = await screen.findByRole("button", { name: /open memo\.txt in stoa/i });
    expect(src).toBeInTheDocument();
  });

  it("expands the trace INLINE showing the REAL stages + actual retrieved content", async () => {
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("Answer.");
      h.onDone(done({
        retrievalNote: "hybrid + reranked (local)",
        trace: {
          stages: [
            { name: "vector", ran: true, detail: "" },
            { name: "lexical", ran: true, detail: "" },
            { name: "rerank", ran: true, detail: "local" },
            { name: "graph_walk", ran: true, detail: "depth=1" },
          ],
          seed_source_ids: ["s1"],
          context_source_ids: ["s1"],
          graph_depth: 1,
          // The ACTUAL retrieved content — real chunk text + traversed concepts.
          chunks: [{ source_title: "memo.txt", text: "Pricing sign-off is the blocker.", brain_id: "b1" }],
          concepts: [{ name: "Pricing sign-off", type: "topic", brain_id: "b1" }],
        },
      }));
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "q?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));

    const how = await screen.findByRole("button", { name: /how stoa found this/i });
    expect(how).not.toBeDisabled(); // it's a real, working affordance now — not a "coming soon" stub
    // Inline expand (no side drawer) — the body appears in place.
    await userEvent.click(how);
    expect(await screen.findByTestId("inline-trace-body")).toBeInTheDocument();
    // Shows the real stage labels (from the backend stage ids), incl. a skipped/ran mix.
    expect(await screen.findByText(/searched by meaning/i)).toBeInTheDocument();
    expect(screen.getByText(/re-ranked the best/i)).toBeInTheDocument();
    expect(screen.getByText(/walked the knowledge graph/i)).toBeInTheDocument();
    // …and the ACTUAL retrieved content: the real chunk text + the traversed concept name.
    expect(screen.getByText(/pricing sign-off is the blocker/i)).toBeInTheDocument();
    expect(screen.getByText(/traversed 1 connected concept/i)).toBeInTheDocument();
  });

  it("the animated typing placeholder does NOT return after the first question", async () => {
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("Answer."); h.onDone(done());
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "first?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("Answer.");
    // Now in the transcript view: the composer is a clean textbox — the animated overlay is GONE. It
    // stays gone even when the (empty, unfocused) box would otherwise re-trigger it, because the
    // transcript composer is pinned `staticPlaceholder` (reserved for the truly-empty first state).
    const transcriptBox = screen.getByLabelText(/ask or add to your brain/i);
    transcriptBox.blur();
    expect(screen.queryByTestId("composer-typed-placeholder")).not.toBeInTheDocument();
    // And it shows the plain placeholder instead.
    expect(transcriptBox).toHaveAttribute("placeholder", expect.stringMatching(/ask research/i));
  });

  it("surfaces the gap-note when present", async () => {
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("Answer.");
      h.onDone(done({ gapNote: "One area looks thinly covered — only one source backs it." }));
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "q?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    expect(await screen.findByText(/thinly covered/i)).toBeInTheDocument();
  });

  it("surfaces a typed provider error with a Retry, keeping nothing faked", async () => {
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onError?.("Model bedrock/nope is not available on bedrock.");
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "q?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));

    expect(await screen.findByText(/not available on bedrock/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("multi-select: adds a second brain and asks ACROSS the set (also_brain_ids), staying on chat", async () => {
    const spy = vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A."); h.onDone(done());
    });
    renderTab();
    await screen.findByRole("heading", { name: /ask research anything/i });
    // Open the multi-select and add "Product" — this must NOT navigate away.
    await userEvent.click(await screen.findByRole("button", { name: /add a brain to ask across/i }));
    await userEvent.click(await screen.findByRole("menuitemcheckbox", { name: /Product/i }));
    // Still on the chat surface (the reported bug was navigating away here).
    expect(screen.getByRole("heading", { name: /ask research anything/i })).toBeInTheDocument();
    // Ask — the combined brain flows through as also_brain_ids.
    const box = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "compare both?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("A.");
    expect(spy.mock.calls[0][2]).toMatchObject({ alsoBrainIds: ["b2"] });
  });

  it("the composer '+' exposes a REAL in-place file input (no navigation to open it)", async () => {
    renderTab();
    await screen.findByRole("heading", { name: /ask research anything/i });
    const input = screen.getByTestId("composer-file-input") as HTMLInputElement;
    expect(input.type).toBe("file");
    expect(input.multiple).toBe(true);
    // Still on the chat surface — the picker gesture itself never navigates.
    expect(screen.getByRole("heading", { name: /ask research anything/i })).toBeInTheDocument();
  });

  it("surfaces the pending-review nudge when sources await review", async () => {
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([
      { source_id: "s1", title: "notes.pdf", created_at: "" },
    ] as never);
    renderTab();
    expect(await screen.findByText(/awaiting your review/i)).toBeInTheDocument();
  });
});

// --- Threads-history: the sidebar toggle + per-conversation continuation ------------------
describe("InteractTab — threads history + per-conversation continuation", () => {
  beforeEach(() => {
    vi.spyOn(client, "listConversations").mockResolvedValue([
      { id: "c1", title: "Q3 launch plan", updated_at: "2026-07-24T10:00:00Z" },
    ] as never);
    vi.spyOn(client, "getConversationMessages").mockResolvedValue({
      conversation: { id: "c1", title: "Q3 launch plan", updated_at: "2026-07-24T10:00:00Z" },
      messages: [
        { role: "user", text: "What did we decide on pricing?", created_at: "2026-07-24T09:00:00Z" },
        { role: "assistant", text: "Pricing sign-off is the blocker.", created_at: "2026-07-24T09:00:05Z" },
      ],
    } as never);
  });

  // The docked rail (desktop) lists the brain's conversations WITHOUT clicking History (in jsdom CSS
  // `lg:` classes don't hide it, so the always-mounted rail is present). The History button is now
  // `lg:hidden` (mobile only) — it opens the Sheet drawer, which renders the SAME list (a 2nd copy).
  it("shows the docked history rail (no click) + a mobile History button that opens the drawer", async () => {
    renderTab();
    await screen.findByRole("heading", { name: /ask research anything/i });
    const rail = await screen.findByTestId("chat-history-rail");
    // The rail lists this brain's conversations with no interaction.
    expect(await within(rail).findByText("Q3 launch plan")).toBeInTheDocument();
    // The mobile History button (accessible name "Chat history") still opens the drawer — a 2nd copy
    // of the list appears (rail + drawer), proving the drawer path still works.
    await userEvent.click(screen.getByRole("button", { name: /^chat history$/i }));
    expect((await screen.findAllByText("Q3 launch plan")).length).toBeGreaterThanOrEqual(2);
  });

  it("selecting a thread in the docked rail renders its prior messages as turns above the composer", async () => {
    renderTab();
    const rail = await screen.findByTestId("chat-history-rail");
    await userEvent.click(await within(rail).findByText("Q3 launch plan"));
    // The durable transcript renders — both the user turn and the assistant turn.
    expect(await screen.findByText(/what did we decide on pricing/i)).toBeInTheDocument();
    expect(await screen.findByText(/pricing sign-off is the blocker/i)).toBeInTheDocument();
  });

  it("a subsequent ask in an open thread (opened from the rail) passes conversationId to the stream", async () => {
    const spy = vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("Yes."); h.onDone(done());
    });
    renderTab();
    const rail = await screen.findByTestId("chat-history-rail");
    await userEvent.click(await within(rail).findByText("Q3 launch plan"));
    await screen.findByText(/pricing sign-off is the blocker/i);

    const box = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "Any update?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("Yes.");
    // The turn threads into the open conversation.
    expect(spy.mock.calls[0][2]).toMatchObject({ conversationId: "c1" });
  });

  it("'New chat' (from the rail) clears the active thread + session transcript, then mints a fresh conversation", async () => {
    const mintSpy = vi.spyOn(client, "createConversation").mockResolvedValue(
      { id: "cBrandNew", title: "brand new?", updated_at: "2026-07-24T13:00:00Z" } as never,
    );
    const spy = vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A."); h.onDone(done());
    });
    renderTab();
    const rail = await screen.findByTestId("chat-history-rail");
    // Open a thread first.
    await userEvent.click(await within(rail).findByText("Q3 launch plan"));
    await screen.findByText(/pricing sign-off is the blocker/i);
    // "New chat" (the rail's) resets to the fresh landing and clears the reopened transcript.
    await userEvent.click(within(rail).getByRole("button", { name: /new chat/i }));
    expect(await screen.findByRole("heading", { name: /ask research anything/i })).toBeInTheDocument();
    expect(screen.queryByText(/pricing sign-off is the blocker/i)).not.toBeInTheDocument();
    // A fresh ask mints a NEW conversation (threaded by default) — not the reopened one, not none.
    const box = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "brand new?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("A.");
    expect(mintSpy).toHaveBeenCalledWith("b1", "brand new?");
    expect(spy.mock.calls[0][2]).toMatchObject({ conversationId: "cBrandNew" });
  });

  // Threaded by DEFAULT: a fresh ask (the user never touched History) now auto-mints a
  // conversation and threads THIS turn into it — the app always builds a real, persisted thread.
  // (The byte-identical single-turn default is reserved for programmatic MCP/CLI callers, which omit
  // conversation_id at the client layer — verified in the useAskStream/client contract tests.)
  it("a fresh ask threads a newly-minted conversation by default", async () => {
    const mintSpy = vi.spyOn(client, "createConversation").mockResolvedValue(
      { id: "cFresh", title: "no thread?", updated_at: "2026-07-24T12:00:00Z" } as never,
    );
    const spy = vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A."); h.onDone(done());
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "no thread?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("A.");
    // Exactly one conversation minted (title derived from the question) + the turn threaded into it.
    expect(mintSpy).toHaveBeenCalledTimes(1);
    expect(mintSpy).toHaveBeenCalledWith("b1", "no thread?");
    expect(spy.mock.calls[0][2]).toMatchObject({ conversationId: "cFresh" });
  });

  // Close the summarized-title loop: the backend upgrades the thread's title to a concise
  // 1-liner AFTER the first exchange completes. So on ask-DONE the surface must invalidate the
  // conversations list, prompting the docked rail + drawer to refetch and show the summary (and the
  // re-sorted updated_at) in-session — no manual refresh / window-refocus / reload.
  //
  // Tested via the OPEN-THREAD continuation path (open an existing thread from the rail, then ask a
  // follow-up) — NOT a fresh ask. A fresh ask also invalidates ["conversations", …] at MINT time, so
  // asserting on the mint path wouldn't prove the DONE-path invalidation. In an open thread no mint
  // happens, so the ONLY code that can invalidate that key is the new done-path — an unambiguous test.
  it("invalidates the conversations list on ask-done so the summarized title surfaces in-session", async () => {
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A."); h.onDone(done());
    });
    const { qc } = renderTab();
    // Open the existing thread from the always-present docked rail (no mint on the continuation path).
    const rail = await screen.findByTestId("chat-history-rail");
    await userEvent.click(await within(rail).findByText("Q3 launch plan"));
    await screen.findByText(/pricing sign-off is the blocker/i);
    // Spy AFTER the open (the open-thread path invalidates the per-conversation transcript key, not
    // the conversations LIST) so the only ["conversations", …] invalidation we can catch is on done.
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const box = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "any update?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("A.");
    // The conversations list was invalidated (on done) so the rail/drawer refresh with the summary +
    // re-sorted updated_at.
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["conversations", "b1"] });
  });

  // Threaded by default, deferred mint: the mint is still DEFERRED to the first send (an
  // abandoned fresh view never litters history), then that first turn threads into the just-minted
  // conversation (via start's override, since the activeConversationId prop can't re-render into the
  // hook the same tick). A second send reuses the same conversation — no re-mint.
  it("mints the conversation ONCE on first send + threads the first turn, then reuses it (deferred mint)", async () => {
    const mintSpy = vi.spyOn(client, "createConversation").mockResolvedValue(
      { id: "cNew", title: "", updated_at: "2026-07-24T11:00:00Z" } as never,
    );
    // A freshly minted thread has no prior transcript yet.
    vi.spyOn(client, "getConversationMessages").mockResolvedValue({
      conversation: { id: "cNew", title: "", updated_at: "2026-07-24T11:00:00Z" },
      messages: [],
    } as never);
    const askSpy = vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A."); h.onDone(done());
    });
    renderTab();
    // Land on the fresh empty view — nothing minted yet (deferred to first send).
    await screen.findByRole("heading", { name: /ask research anything/i });
    expect(mintSpy).not.toHaveBeenCalled();

    // First send mints the thread exactly once and threads THIS turn into it (no lost first turn).
    const box = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "first turn?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("A.");
    expect(mintSpy).toHaveBeenCalledTimes(1);
    expect(mintSpy).toHaveBeenCalledWith("b1", "first turn?");
    expect(askSpy.mock.calls[0][2]).toMatchObject({ conversationId: "cNew" });

    // A SECOND send reuses the same conversation — no re-mint, threaded into the same id.
    const box2 = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box2, "second turn?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    // Both turns' answers accumulate (the first turn's "A." remains + the second's) — assert two.
    await vi.waitFor(() => expect(screen.getAllByText("A.")).toHaveLength(2));
    expect(mintSpy).toHaveBeenCalledTimes(1);
    expect(askSpy).toHaveBeenCalledTimes(2);
    expect(askSpy.mock.calls[1][2]).toMatchObject({ conversationId: "cNew" });
    // The accumulating transcript keeps BOTH questions on screen (the key regression fixed).
    expect(screen.getByText("first turn?")).toBeInTheDocument();
    expect(screen.getByText("second turn?")).toBeInTheDocument();
  });

  // Re-entrancy guard: a double-Enter during the createConversation await window must not mint
  // two empty threads NOR fire an unthreaded turn + a second overlapping stream.
  it("two rapid sends during a pending mint: createConversation fires ONCE + never double-streams (re-entrant guard)", async () => {
    let resolveMint!: (c: Conversation) => void;
    const mintSpy = vi.spyOn(client, "createConversation").mockImplementation(
      () => new Promise<Conversation>((res) => { resolveMint = res; }),
    );
    vi.spyOn(client, "getConversationMessages").mockResolvedValue({
      conversation: { id: "cNew", title: "", updated_at: "" },
      messages: [],
    } as never);
    const askSpy = vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A."); h.onDone(done());
    });
    renderTab();
    // Fresh view — the first send mints (threaded by default). No "arm" step anymore.
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "first turn?");
    // Two Enters in ONE commit window — both land while createConversation is still pending (the
    // active state can't settle across the await, and the landing composer's busy gate hasn't
    // committed yet), so ONLY the ref guard can stop the re-entrant mint.
    act(() => {
      fireEvent.keyDown(box, { key: "Enter", code: "Enter" });
      fireEvent.keyDown(box, { key: "Enter", code: "Enter" });
    });
    // Exactly one thread minted — the re-entrant submit was ignored (no duplicate empty thread).
    expect(mintSpy).toHaveBeenCalledTimes(1);

    // Resolve the mint; the single first turn threads into it.
    await act(async () => { resolveMint({ id: "cNew", title: "", updated_at: "" }); });
    await screen.findByText("A.");
    // Exactly one stream — no unthreaded/overlapping second turn.
    expect(askSpy).toHaveBeenCalledTimes(1);
    expect(askSpy.mock.calls[0][2]).toMatchObject({ conversationId: "cNew" });
  });
});

// --- Docked history rail (piece A): persistent desktop rail + collapse/persist -------------------
describe("InteractTab — docked history rail (desktop)", () => {
  beforeEach(() => {
    vi.spyOn(client, "listConversations").mockResolvedValue([
      { id: "c1", title: "Q3 launch plan", updated_at: "2026-07-24T10:00:00Z" },
    ] as never);
  });

  it("renders the docked rail as a labelled nav region with a Collapse toggle (expanded by default)", async () => {
    renderTab();
    const rail = await screen.findByTestId("chat-history-rail");
    // Labelled region for a11y.
    expect(rail).toHaveAttribute("aria-label", "Chat history");
    expect(rail.tagName).toBe("NAV");
    // Expanded (default): the list + its "New chat" are visible, and the toggle offers "Collapse".
    expect(await within(rail).findByText("Q3 launch plan")).toBeInTheDocument();
    expect(within(rail).getByRole("button", { name: /new chat/i })).toBeInTheDocument();
    expect(within(rail).getByRole("button", { name: /collapse chat history/i })).toBeInTheDocument();
  });

  it("the Collapse toggle collapses the rail (hides the list) + persists to localStorage; Expand restores", async () => {
    renderTab();
    const rail = await screen.findByTestId("chat-history-rail");
    await within(rail).findByText("Q3 launch plan");

    // Collapse → the list is hidden, the persisted flag is written, and only an "Expand" affordance
    // remains (a thin reopen strip).
    await userEvent.click(within(rail).getByRole("button", { name: /collapse chat history/i }));
    expect(within(rail).queryByText("Q3 launch plan")).not.toBeInTheDocument();
    expect(localStorage.getItem("stoa.chatHistoryCollapsed")).toBe("true");
    const expand = within(rail).getByRole("button", { name: /expand chat history/i });
    expect(expand).toBeInTheDocument();

    // Expand → the list returns and the flag flips back.
    await userEvent.click(expand);
    expect(await within(rail).findByText("Q3 launch plan")).toBeInTheDocument();
    expect(localStorage.getItem("stoa.chatHistoryCollapsed")).toBe("false");
  });

  it("honors a persisted collapsed state on mount (rail starts collapsed, list hidden)", async () => {
    localStorage.setItem("stoa.chatHistoryCollapsed", "true");
    renderTab();
    const rail = await screen.findByTestId("chat-history-rail");
    // Starts collapsed — the list is NOT shown, only the Expand affordance is.
    expect(within(rail).getByRole("button", { name: /expand chat history/i })).toBeInTheDocument();
    expect(within(rail).queryByText("Q3 launch plan")).not.toBeInTheDocument();
  });

  it("the History button is present (mobile drawer trigger) even with the rail docked", async () => {
    renderTab();
    await screen.findByTestId("chat-history-rail");
    // The `lg:hidden` History button (accessible name "Chat history") stays in the DOM for mobile;
    // jsdom doesn't apply the CSS that hides it at lg+, so we assert presence, not visibility.
    expect(screen.getByRole("button", { name: /^chat history$/i })).toBeInTheDocument();
  });
});

// --- Accumulating transcript + stick-to-bottom -----------------
describe("InteractTab — accumulating transcript + stick-to-bottom", () => {
  beforeEach(() => {
    vi.spyOn(client, "createConversation").mockResolvedValue(
      { id: "cAcc", title: "", updated_at: "2026-07-24T12:00:00Z" } as never,
    );
    vi.spyOn(client, "listConversations").mockResolvedValue([] as never);
  });

  it("a follow-up threads the SAME conversation AND keeps the prior turn on screen (accumulation)", async () => {
    const askSpy = vi.spyOn(client, "askStream").mockImplementation(async (_b, q: string, _o, h: AskStreamHandlers) => {
      // Echo the question back into the answer so each turn's answer is distinguishable.
      h.onToken(`answer to: ${q}`);
      h.onDone(done({ citations: [{ n: 1, source_title: `src-${q}.txt`, ref: "chunk:x" }] }));
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "first question?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText(/answer to: first question\?/);

    // Follow-up — threads the SAME (just-minted) conversation.
    const box2 = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box2, "second question?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText(/answer to: second question\?/);

    // The PRIOR turn REMAINS — both questions AND both answers are on screen (the core regression:
    // the old code erased the first turn on a follow-up).
    expect(screen.getByText("first question?")).toBeInTheDocument();
    expect(screen.getByText("second question?")).toBeInTheDocument();
    expect(screen.getByText(/answer to: first question\?/)).toBeInTheDocument();
    expect(screen.getByText(/answer to: second question\?/)).toBeInTheDocument();
    // Both turns threaded the SAME conversation (mint happened once, on the first send).
    expect(askSpy.mock.calls[0][2]).toMatchObject({ conversationId: "cAcc" });
    expect(askSpy.mock.calls[1][2]).toMatchObject({ conversationId: "cAcc" });
  });

  it("on done, the completed turn is snapshotted with its answer AND its Sources (full provenance kept)", async () => {
    // Key the answer on the question so the first turn's answer is uniquely identifiable after a
    // follow-up (a fixed answer would collide with the in-flight second turn and be ambiguous).
    vi.spyOn(client, "askStream").mockImplementation(async (_b, q: string, _o, h: AskStreamHandlers) => {
      if (/alice/i.test(q)) {
        h.onToken("Alice joined in 2020 [1].");
        h.onDone(done({
          citations: [{ n: 1, source_title: "notes.txt", ref: "chunk:x" }],
          sources: [{ n: [1], source_id: "s1", source_title: "notes.txt", brain_id: "b1",
                      stoa_url: "http://localhost:3000/brains/b1/sources/s1#passage-0" }],
        }));
      } else {
        h.onToken("Some other answer.");
        h.onDone(done());
      }
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "When did Alice join?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText(/Alice joined in 2020/);

    // Ask a SECOND question — the FIRST completed turn (now snapshotted into the session transcript)
    // must KEEP its full-fidelity Sources block, not be downgraded to prose.
    const box2 = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box2, "anything else?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText(/Some other answer/);

    // The snapshotted first turn still shows its answer AND its hotlinked source row.
    expect(screen.getByText(/Alice joined in 2020/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /open notes\.txt in stoa/i })).toBeInTheDocument();
    // No double-render: the just-finished first answer appears exactly ONCE.
    expect(screen.getAllByText(/Alice joined in 2020/)).toHaveLength(1);
  });

  it("stick-to-bottom: a new token does NOT scroll when the reader has scrolled up; DOES when at bottom", async () => {
    // Drive the stream token-by-token via an externally-resolved gate so we can assert scroll
    // behavior between tokens with the container in a known scroll state.
    let emit!: (t: string) => void;
    let finish!: () => void;
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      await new Promise<void>((resolve) => {
        emit = (t: string) => h.onToken(t);
        finish = () => { h.onDone(done()); resolve(); };
      });
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "stream please");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));

    const scroller = await screen.findByTestId("chat-scroll");
    const scrollToSpy = vi.fn();
    (scroller as HTMLElement).scrollTo = scrollToSpy as never;
    // Give the container a real scrollable geometry (jsdom leaves these at 0).
    Object.defineProperty(scroller, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(scroller, "clientHeight", { value: 400, configurable: true });

    // "at-bottom" is captured from SCROLL events (not recomputed on content growth), so each case
    // sets scrollTop THEN fires a scroll event to update the tracker — mirroring a real user scroll.
    const scrollTo = (top: number) => {
      Object.defineProperty(scroller, "scrollTop", { value: top, configurable: true });
      fireEvent.scroll(scroller);
    };

    // Case 1 — reader has scrolled UP (far from the bottom): a new token must NOT auto-scroll.
    await act(async () => { scrollTo(100); });
    scrollToSpy.mockClear();
    await act(async () => { emit("token-while-scrolled-up "); });
    expect(scrollToSpy).not.toHaveBeenCalled();

    // Case 2 — reader parked AT the bottom: a new token DOES keep the view pinned.
    await act(async () => { scrollTo(600); }); // 1000-400-600=0 ≤ 64 → at bottom
    scrollToSpy.mockClear();
    await act(async () => { emit("token-while-at-bottom "); });
    expect(scrollToSpy).toHaveBeenCalled();

    await act(async () => { finish(); });
  });

  // Review fix (BLOCKING): reopening a thread must show a FRESH transcript incl. follow-ups sent this
  // session — never a stale frozen-cache copy missing a message the user just sent.
  it("reopening a thread refetches its transcript (a follow-up sent this session is NOT lost to stale cache)", async () => {
    // Two saved threads. Thread A starts with one durable turn; after we ask a follow-up in it, the
    // backend transcript for A GROWS — a second getConversationMessages(A) returns the follow-up too.
    vi.spyOn(client, "listConversations").mockResolvedValue([
      { id: "cA", title: "Thread A", updated_at: "2026-07-24T10:00:00Z" },
      { id: "cB", title: "Thread B", updated_at: "2026-07-24T09:00:00Z" },
    ] as never);
    let aReopens = 0;
    vi.spyOn(client, "getConversationMessages").mockImplementation(async (id: string) => {
      if (id === "cB") {
        return { conversation: { id: "cB", title: "Thread B", updated_at: "" }, messages: [
          { role: "user", text: "B question", created_at: "2026-07-24T08:00:00Z" },
          { role: "assistant", text: "B answer", created_at: "2026-07-24T08:00:05Z" },
        ] } as never;
      }
      // Thread A: first open → just the original turn; after the follow-up → original + follow-up.
      aReopens += 1;
      const msgs = [
        { role: "user", text: "A original question", created_at: "2026-07-24T07:00:00Z" },
        { role: "assistant", text: "A original answer", created_at: "2026-07-24T07:00:05Z" },
      ];
      if (aReopens >= 2) msgs.push(
        { role: "user", text: "A follow-up asked this session", created_at: "2026-07-24T07:10:00Z" },
        { role: "assistant", text: "A follow-up answer", created_at: "2026-07-24T07:10:05Z" },
      );
      return { conversation: { id: "cA", title: "Thread A", updated_at: "" }, messages: msgs } as never;
    });
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("live follow-up answer."); h.onDone(done());
    });
    renderTab();
    // The docked rail is always present (desktop) — select threads there, no History click needed.
    const rail = await screen.findByTestId("chat-history-rail");

    // Open A, ask a follow-up (threads into A, persisted backend-side + shown via session `turns`).
    await userEvent.click(await within(rail).findByText("Thread A"));
    await screen.findByText(/A original question/);
    const box = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "A follow-up asked this session?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("live follow-up answer.");

    // Switch to B, then reopen A → A's transcript must be REFETCHED (fresh), showing the follow-up
    // message we sent — not the stale one-turn cache.
    await userEvent.click(await within(rail).findByText("Thread B"));
    await screen.findByText(/B question/);
    await userEvent.click(await within(rail).findByText("Thread A"));
    // The durable follow-up message is present (refetch happened) — the reported bug was it vanishing.
    expect(await screen.findByText(/A follow-up asked this session/)).toBeInTheDocument();
    expect(screen.getByText(/A original question/)).toBeInTheDocument();
  });

  // Review fix (SMALL 1): a STOPPED partial answer must survive the next ask — committed into the
  // transcript like a normal completed turn, not silently erased.
  it("a stopped turn REMAINS in the transcript when the next question is asked", async () => {
    // First ask streams a partial then PARKS (never resolves) so the stream is still "streaming" when
    // we hit Escape → the hook's stop() sets status "stopped". The SECOND ask completes normally.
    let call = 0;
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      call += 1;
      if (call === 1) {
        h.onToken("partial stopped answer");
        await new Promise<void>(() => {}); // park: keep the stream in-flight until stop() intervenes
      } else {
        h.onToken("second answer done."); h.onDone(done());
      }
    });
    renderTab();
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "first question to stop?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText(/partial stopped answer/);
    // Stop the stream (Escape or the Stop button both call stop(); use the hook's stop via Escape).
    await act(async () => { fireEvent.keyDown(window, { key: "Escape" }); });
    // Now ask a second question — the stopped partial must NOT be erased.
    const box2 = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box2, "second question after stop?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("second answer done.");
    // Both the stopped partial AND the new answer are on screen (the stopped turn was kept).
    expect(screen.getByText(/partial stopped answer/)).toBeInTheDocument();
    expect(screen.getByText("first question to stop?")).toBeInTheDocument();
    expect(screen.getByText("second question after stop?")).toBeInTheDocument();
  });

  // Review fix (SMALL 2): the OPEN-THREAD continuation path is guarded against re-entry — two
  // synchronous submits in one tick fire only ONE stream (no orphaned overlapping stream).
  it("two synchronous sends in an open thread fire the stream ONCE (re-entrant continuation guard)", async () => {
    vi.spyOn(client, "listConversations").mockResolvedValue([
      { id: "c1", title: "Open thread", updated_at: "2026-07-24T10:00:00Z" },
    ] as never);
    vi.spyOn(client, "getConversationMessages").mockResolvedValue({
      conversation: { id: "c1", title: "Open thread", updated_at: "" },
      messages: [{ role: "user", text: "prior", created_at: "" }, { role: "assistant", text: "prior a", created_at: "" }],
    } as never);
    let resolveAsk!: () => void;
    const askSpy = vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A.");
      await new Promise<void>((resolve) => { resolveAsk = () => { h.onDone(done()); resolve(); }; });
    });
    renderTab();
    // Open the thread (from the always-present docked rail) so the continuation (non-mint) path runs.
    const rail = await screen.findByTestId("chat-history-rail");
    await userEvent.click(await within(rail).findByText("Open thread"));
    await screen.findByText(/prior a/);
    const box = screen.getByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "continuation question?");
    // Two Enters in ONE commit window — only the ref guard can stop the re-entrant start().
    act(() => {
      fireEvent.keyDown(box, { key: "Enter", code: "Enter" });
      fireEvent.keyDown(box, { key: "Enter", code: "Enter" });
    });
    // Exactly one stream started — the re-entrant submit was ignored.
    expect(askSpy).toHaveBeenCalledTimes(1);
    await act(async () => { resolveAsk(); });
    await screen.findByText("A.");
    expect(askSpy).toHaveBeenCalledTimes(1);
  });
});

// The inline-[n] → source-scroll integration. AnswerBlock owns both the Markdown (which
// renders clickable `[n]` markers when given onCiteClick) and the Sources/Citations region, so it's
// the unit under test. It's exported for direct prop-driven testing (driving the full InteractTab +
// useAskStream + BrainContext for this is unnecessary indirection).
function renderAnswer(over: Partial<Parameters<typeof AnswerBlock>[0]> = {}) {
  const props: Parameters<typeof AnswerBlock>[0] = {
    text: "",
    streaming: false,
    status: "done",
    errorMessage: "",
    embedderNote: "",
    retrievalNote: "",
    citations: [] as Citation[],
    sources: [] as SourceProvenance[],
    gapNote: "",
    trace: null,
    onRetry: () => {},
    ...over,
  };
  return render(
    <MemoryRouter initialEntries={["/brains/b1"]}>
      <AnswerBlock {...props} />
    </MemoryRouter>,
  );
}

describe("AnswerBlock — inline [n] → source scroll+flash", () => {
  it("clicking inline [2] scrolls to the source whose data-cite-n includes 2 (the NUMBER, not the row ordinal)", async () => {
    // Deliberately make the citation number DISAGREE with the row ordinal: the source backing
    // citation [2] is the FIRST row (ordinal 1); ordinal 2 backs citation [1]. A correct impl
    // targets data-cite-n~="2" (→ "alpha"); an ordinal-based bug would wrongly land on "beta".
    const sources: SourceProvenance[] = [
      { n: [2, 4], source_id: "sA", source_title: "alpha.txt", brain_id: "b1",
        stoa_url: "http://localhost:3000/brains/b1/sources/sA#passage-0" },
      { n: [1], source_id: "sB", source_title: "beta.txt", brain_id: "b1",
        stoa_url: "http://localhost:3000/brains/b1/sources/sB#passage-0" },
    ];
    let scrolledEl: Element | null = null;
    vi.spyOn(HTMLElement.prototype, "scrollIntoView").mockImplementation(function (this: Element) {
      scrolledEl = this;
    });

    renderAnswer({ text: "Pricing sign-off is the blocker [2].", sources });

    // Markdown rendered the inline [2] as a clickable CiteMarker button.
    const marker = screen.getByRole("button", { name: /jump to source 2/i });
    await userEvent.click(marker);

    // scrollIntoView fired on the row whose data-cite-n contains the citation NUMBER 2 → "alpha".
    expect(scrolledEl).not.toBeNull();
    expect(scrolledEl!.getAttribute("data-cite-n")).toBe("2 4");
    expect(scrolledEl!.textContent).toMatch(/alpha\.txt/);
    expect(scrolledEl!.textContent).not.toMatch(/beta\.txt/); // NOT the ordinal-2 row
    // …and it flashes (the class is added synchronously; removed later via setTimeout).
    expect(scrolledEl!).toHaveClass("cite-target-flash");
  });

  it("keeps a CLICKABLE (button) source row in the tab order — no tabindex=-1 — while a non-clickable (div) row gets it", async () => {
    // Two sources: one resolvable (same-origin stoa_url → SourcesBlock renders a motion.button, in
    // the tab order) backing [5], one unresolvable (no route → motion.div, NOT focusable) backing
    // [6]. jsdom's origin is http://localhost:3000, so the first stoa_url is same-origin/clickable.
    const sources: SourceProvenance[] = [
      { n: [5], source_id: "sClickable", source_title: "clickable.txt", brain_id: "b1",
        stoa_url: "http://localhost:3000/brains/b1/sources/sClickable#passage-0" },
      // No brain_id and an empty stoa_url → resolveRoute returns null → non-clickable div row.
      { n: [6], source_id: "sPlain", source_title: "plain.txt", stoa_url: "" },
    ];
    let scrolledEl: Element | null = null;
    vi.spyOn(HTMLElement.prototype, "scrollIntoView").mockImplementation(function (this: Element) {
      scrolledEl = this;
    });

    renderAnswer({ text: "See [5] and also [6].", sources });

    // Sanity: the clickable source really did render as a <button> (in the tab order); the plain one
    // as a non-focusable <div>.
    const clickableRow = screen.getByRole("button", { name: /open clickable\.txt in stoa/i });
    expect(clickableRow.tagName).toBe("BUTTON");

    // Click inline [5] → lands on the clickable BUTTON row. It must NOT be given tabindex=-1
    // (that would pull the real, already-tabbable button OUT of sequential Tab navigation).
    await userEvent.click(screen.getByRole("button", { name: /jump to source 5/i }));
    expect((scrolledEl as unknown as HTMLElement).tagName).toBe("BUTTON");
    expect((scrolledEl as unknown as HTMLElement).getAttribute("tabindex")).toBeNull();
    expect((scrolledEl as unknown as HTMLElement).tabIndex).toBe(0); // still keyboard-tabbable

    // Click inline [6] → lands on the plain DIV row, which IS made programmatically focusable.
    await userEvent.click(screen.getByRole("button", { name: /jump to source 6/i }));
    expect((scrolledEl as unknown as HTMLElement).tagName).toBe("DIV");
    expect((scrolledEl as unknown as HTMLElement).getAttribute("tabindex")).toBe("-1");
  });

  it("falls back to scrolling the whole Sources region when no data-cite-n matches (Citations fallback — no throw, no dead click)", async () => {
    // No structured sources → AnswerBlock renders the flat <Citations>, whose rows carry NO
    // data-cite-n. Clicking a marker must still scroll (the region container) rather than no-op/throw.
    let scrolledEl: Element | null = null;
    vi.spyOn(HTMLElement.prototype, "scrollIntoView").mockImplementation(function (this: Element) {
      scrolledEl = this;
    });

    renderAnswer({
      text: "Answer [1].",
      sources: [],
      citations: [{ n: 1, source_title: "memo.txt", ref: "chunk:x" }],
    });

    const marker = screen.getByRole("button", { name: /jump to source 1/i });
    await expect(userEvent.click(marker)).resolves.not.toThrow();

    // The graceful fallback scrolled the sources-region container itself.
    expect(scrolledEl).not.toBeNull();
    expect((scrolledEl as unknown as HTMLElement).getAttribute("data-testid")).toBe("answer-sources-region");
  });
});

// --- Reflect the active conversation in `?c=` so "Back to brain" restores the chat ---------
describe("InteractTab — `?c=` conversation-in-URL lifecycle (Bug 1)", () => {
  it("mounting with `?c=<id>` opens that thread (loads + renders its durable transcript)", async () => {
    const getMessages = vi.spyOn(client, "getConversationMessages").mockResolvedValue({
      conversation: { id: "cDeep", title: "Deep-linked", updated_at: "" },
      messages: [
        { role: "user", text: "restored user question", created_at: "" },
        { role: "assistant", text: "restored assistant answer", created_at: "" },
      ],
    } as never);
    renderTab("/brains/b1?tab=interact&c=cDeep");
    // The thread was reopened from the URL — its transcript loaded + rendered as prior turns.
    expect(await screen.findByText(/restored user question/)).toBeInTheDocument();
    expect(await screen.findByText(/restored assistant answer/)).toBeInTheDocument();
    expect(getMessages).toHaveBeenCalledWith("cDeep");
  });

  it("minting a fresh conversation writes `?c=<id>` into the URL (preserving tab)", async () => {
    vi.spyOn(client, "createConversation").mockResolvedValue(
      { id: "cMinted", title: "", updated_at: "" } as never,
    );
    vi.spyOn(client, "askStream").mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
      h.onToken("A."); h.onDone(done());
    });
    renderTab("/brains/b1?tab=interact");
    const box = await screen.findByLabelText(/ask or add to your brain/i);
    await userEvent.type(box, "mint me?");
    await userEvent.click(screen.getByRole("button", { name: /send/i }));
    await screen.findByText("A.");
    // The just-minted conversation is now reflected in the URL, alongside the preserved tab.
    await vi.waitFor(() => {
      const search = screen.getByTestId("loc-search").textContent ?? "";
      expect(search).toContain("c=cMinted");
      expect(search).toContain("tab=interact");
    });
  });

  it("reopening a thread from the rail writes `?c=<id>`; 'New chat' clears it", async () => {
    vi.spyOn(client, "listConversations").mockResolvedValue([
      { id: "cRail", title: "Rail thread", updated_at: "2026-07-24T10:00:00Z" },
    ] as never);
    vi.spyOn(client, "getConversationMessages").mockResolvedValue({
      conversation: { id: "cRail", title: "Rail thread", updated_at: "" },
      messages: [{ role: "user", text: "rail q", created_at: "" }, { role: "assistant", text: "rail a", created_at: "" }],
    } as never);
    renderTab("/brains/b1?tab=interact");
    const rail = await screen.findByTestId("chat-history-rail");
    await userEvent.click(await within(rail).findByText("Rail thread"));
    await screen.findByText(/rail a/);
    // Reopening reflected the conversation in the URL.
    await vi.waitFor(() => expect(screen.getByTestId("loc-search").textContent).toContain("c=cRail"));
    // "New chat" clears `?c=` (but keeps the tab) so a refresh/Back won't restore the cleared thread.
    await userEvent.click(within(rail).getByRole("button", { name: /new chat/i }));
    await vi.waitFor(() => {
      const search = screen.getByTestId("loc-search").textContent ?? "";
      expect(search).not.toContain("c=cRail");
      expect(search).toContain("tab=interact");
    });
  });
});

// --- Reopened assistant turns render through AnswerBlock (clickable [n] + Sources) ---------
describe("InteractTab — reopened turns render provenance (Bug 2)", () => {
  it("a reopened assistant turn WITH sources renders clickable [n] + a Sources row", async () => {
    vi.spyOn(client, "listConversations").mockResolvedValue([
      { id: "cSrc", title: "Sourced thread", updated_at: "2026-07-24T10:00:00Z" },
    ] as never);
    vi.spyOn(client, "getConversationMessages").mockResolvedValue({
      conversation: { id: "cSrc", title: "Sourced thread", updated_at: "" },
      messages: [
        { role: "user", text: "what backs this?", created_at: "" },
        {
          role: "assistant",
          text: "The blocker is pricing sign-off [1].",
          created_at: "",
          sources: [
            { n: [1], source_id: "s1", source_title: "memo.txt", brain_id: "b1",
              stoa_url: "http://localhost:3000/brains/b1/sources/s1#passage-0" },
          ],
        },
      ],
    } as never);
    renderTab("/brains/b1?tab=interact&c=cSrc");
    // The saved assistant answer rendered its prose…
    expect(await screen.findByText(/the blocker is pricing sign-off/i)).toBeInTheDocument();
    // …with a CLICKABLE inline [1] marker (a button, not inert text)…
    expect(screen.getByRole("button", { name: /jump to source 1/i })).toBeInTheDocument();
    // …and a hotlinked Sources row listing the original.
    expect(screen.getByRole("button", { name: /open memo\.txt in stoa/i })).toBeInTheDocument();
    // Clicking the marker fires the scroll integration without throwing (jsdom no-ops scrollIntoView).
    await expect(
      userEvent.click(screen.getByRole("button", { name: /jump to source 1/i })),
    ).resolves.not.toThrow();
  });

  it("a reopened assistant turn with NO sources renders prose with no crash + NO empty Sources block", async () => {
    vi.spyOn(client, "listConversations").mockResolvedValue([
      { id: "cBare", title: "Bare thread", updated_at: "2026-07-24T10:00:00Z" },
    ] as never);
    vi.spyOn(client, "getConversationMessages").mockResolvedValue({
      conversation: { id: "cBare", title: "Bare thread", updated_at: "" },
      messages: [
        { role: "user", text: "legacy question", created_at: "" },
        // A legacy/no-source assistant turn: sources omitted (null / pre-migration row).
        { role: "assistant", text: "A legacy answer with a [1] marker.", created_at: "" },
      ],
    } as never);
    renderTab("/brains/b1?tab=interact&c=cBare");
    // The user turn renders as its bubble; the assistant prose renders (the [1] marker included).
    expect(await screen.findByText(/legacy question/)).toBeInTheDocument();
    expect(await screen.findByText(/a legacy answer with a/i)).toBeInTheDocument();
    // Crucially: NO empty "Sources (0)" block (SourcesBlock returns null on empty; the sources region
    // renders only the flat Citations fallback, which is also empty here → nothing).
    expect(screen.queryByText(/sources \(/i)).not.toBeInTheDocument();
    // Unified with a live no-source turn, the [1] marker is a graceful button (onCiteClick is always
    // wired in AnswerBlock so live + reopened turns can't drift). Clicking it must NEVER crash — it
    // falls back to scrolling the (empty) region, exactly as a live no-source answer does.
    const marker = screen.queryByRole("button", { name: /jump to source 1/i });
    if (marker) await expect(userEvent.click(marker)).resolves.not.toThrow();
  });
});
