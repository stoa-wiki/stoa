import { Fragment, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { motion } from "motion/react";
import { AlertTriangle, ArrowDown, History, Plus, Terminal } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Composer } from "@/components/patterns/Composer";
import { ChatBrainSelector } from "@/components/patterns/ChatBrainSelector";
import { LocationBadge } from "@/components/patterns/LocationBadge";
import { Markdown } from "@/components/Markdown";
import { Citations } from "@/components/Citations";
import { SourcesBlock } from "@/components/provenance/SourcesBlock";
import { InlineTrace } from "@/components/provenance/InlineTrace";
import { GapNote } from "@/components/provenance/GapNote";
import { ThreadsSidebar } from "./ThreadsSidebar";
import { ChatHistoryRail, useChatHistoryCollapsed } from "./ChatHistoryRail";
import { useAskStream } from "@/hooks/useAskStream";
import { usePendingReviewCount } from "@/hooks/usePendingReview";
import { useHostingEdition } from "@/hooks/useHostingEdition";
import { useBrainState } from "@/state/BrainContext";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createConversation, getConversationMessages } from "@/api/client";
import type { Brain, Citation, ConversationMessage, RetrievalTrace, SourceProvenance } from "@/api/types";

// A stable empty-transcript reference — so `priorMessages` keeps a constant identity when there's no
// active thread (query disabled → no data), instead of a fresh `[]` each render churning the effects.
const NO_MESSAGES: ConversationMessage[] = [];

// One COMPLETED session turn — a full-fidelity snapshot of a finished ask: the question + the
// answer AND its provenance (Sources/trace/gap-note). Kept so an accumulating transcript can re-render
// each earlier turn with everything it showed live — not downgraded to plain prose.
interface Turn {
  question: string;
  text: string;
  citations: Citation[];
  sources: SourceProvenance[];
  gapNote: string;
  trace: RetrievalTrace | null;
  embedderNote: string;
  retrievalNote: string;
}

// A thread title derived from the first question: collapse whitespace + truncate to ~60 chars (the
// backend stores whatever we send; an empty string leaves it "Untitled" in the sidebar). Passed on
// mint so History shows a sensible, first-question-derived label immediately.
function deriveTitle(question: string): string {
  const clean = question.replace(/\s+/g, " ").trim();
  return clean.length > 60 ? clean.slice(0, 59).trimEnd() + "…" : clean;
}

// "Is the scroll container parked at (near) the bottom?" — within ~64px counts as at-bottom, so a
// reader who's followed the stream down stays pinned while one scrolled up (even a little) is left
// alone. jsdom leaves scrollHeight/clientHeight/scrollTop at 0, so an untouched test container reads
// as at-bottom (0 - 0 - 0 <= 64) — matching the old always-scroll behavior for existing tests.
const BOTTOM_THRESHOLD_PX = 64;
function isNearBottom(el: HTMLElement): boolean {
  return el.scrollHeight - el.clientHeight - el.scrollTop <= BOTTOM_THRESHOLD_PX;
}

/**
 * The Interact tab — stoa's two-way landing (chat OR ingest entry) with the cited streamed answer.
 * Reskin of ChatView + useAskStream onto the design's InteractTab: an empty landing (greeting +
 * composer at the top + pending-review nudge + starter prompts), then a transcript of turns with the
 * cited answer + the full provenance layer.
 *
 * Provenance (wired to the real backend contract):
 *   • Hotlinked Sources block — each source opens the exact passage in stoa (`stoa_url`).
 *   • "How stoa found this" — an INLINE expand/collapse under the answer (was a side
 *     drawer) that shows the REAL ordered stages + the ACTUAL retrieved chunks + traversed concepts,
 *     brain-labelled for multi-brain queries.
 *   • "What ran" — the glanceable summary on the trace trigger + the honest `retrieval_note`.
 *   • Gap-note — surfaced inline when the graph flags stale/thin/conflicting coverage.
 * No faked steps: the trace renders exactly the stages/chunks/concepts the pipeline reported
 * (included on every ask since it's free to compute), and each affordance renders nothing when
 * there's no real data.
 */
export function InteractTab({ brain }: { brain: Brain }) {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { combinedBrainIds, model, stagePendingFiles } = useBrainState();
  const qc = useQueryClient();

  // The composer "+": the file dialog opens IN PLACE (no navigation to open it); the
  // picked files are staged and the Ingest tab drains them into its denoise/review flow. This is the
  // ingest destination — the picker gesture itself never bounces the user off the chat surface.
  const addFiles = (files: File[]) => {
    stagePendingFiles(files);
    navigate(`/brains/${brain.id}?tab=ingest`);
  };

  // Per-conversation continuation — THREADED BY DEFAULT. The app chat always builds a real,
  // persisted conversation; the ephemeral single-turn default is reserved for programmatic callers
  // (MCP/CLI), which omit conversation_id at the client layer. The surface has two lifecycles:
  //   1. Fresh visit — `activeConversationId` null. The FIRST ask auto-mints a conversation (titled
  //      from the question) and threads THIS turn into it via start's override (the prop can't
  //      re-render into the hook the same tick). Deferring the mint to first send means an
  //      abandoned/empty view never litters history. Mint failure → fall back to a single-turn
  //      answer (never drop the question).
  //   2. Open thread — the user selected a saved thread in the sidebar. Its durable transcript loads
  //      as prior turns above the live composer; subsequent asks thread into it.
  //
  // TWO distinct ids, deliberately (this split is load-bearing — see the durable-transcript query):
  //   • `activeConversationId` — which conversation the NEXT ask threads into (the hook prop). Set on
  //     BOTH the auto-mint AND a sidebar-open.
  //   • `reopenedConversationId` — which conversation's DURABLE transcript to display as prior turns.
  //     Set ONLY on a sidebar-open. It stays null for an auto-minted conversation, because that
  //     conversation's turns are ALREADY rendered from the session-local `turns` list — loading its
  //     freshly-persisted transcript here too would double-render every turn.
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [reopenedConversationId, setReopenedConversationId] = useState<string | null>(null);
  // The MOBILE history drawer's open/closed state (the History button toggles it; < `lg` only).
  const [historyOpen, setHistoryOpen] = useState(false);
  // The DESKTOP docked rail's collapsed preference (persisted per-device in localStorage). Inert on
  // mobile (the rail is `lg:flex`, hidden below `lg` — the drawer covers small screens there).
  const [historyCollapsed, setHistoryCollapsed] = useChatHistoryCollapsed();

  // The REOPENED thread's durable transcript, rendered as prior turns above the live answer. Driven
  // by a keyed query (NOT an imperative fetch) so switching threads can't lose a last-resolve-wins
  // race: open A then B and B renders even if A's response lands later, because the query key
  // discriminates by conversationId. Disabled unless a thread was REOPENED from the sidebar — a fresh
  // auto-minted conversation renders its turns from the session `turns` list instead (never both).
  // `staleTime: Infinity` + `refetchOnWindowFocus: false` FREEZE the reopened transcript at what it
  // was when reopened: subsequent asks in the thread accumulate in session `turns`, so a background
  // refetch can't fold those just-persisted turns back into `priorMessages` and double-render them.
  const { data: transcript } = useQuery({
    queryKey: ["conversation", reopenedConversationId],
    queryFn: () => getConversationMessages(reopenedConversationId!),
    enabled: !!reopenedConversationId,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
  });
  // Per-key data: when the query is disabled (no reopened thread) `transcript` is undefined → no prior
  // turns. On a reopened thread it's that thread's transcript (never a stale other-thread render).
  const priorMessages = transcript?.messages ?? NO_MESSAGES;

  // Re-entrant-mint guard: a double-Enter during the `await createConversation()` window could
  // otherwise mint TWO threads (or fire an unthreaded turn + a second overlapping stream), because
  // the landing composer has no busy gate committed yet and activeConversationId can't settle across
  // the await. The ref is checked/set SYNCHRONOUSLY (before the await) so it's timing-robust;
  // `minting` is the render-visible mirror that busies the landing composer.
  const mintingRef = useRef(false);
  const [minting, setMinting] = useState(false);

  // Double-append guard for the done→snapshot effect: the effect fires whenever `status` re-settles
  // to "done", but a finished ask must be committed to `turns` EXACTLY once. `committedRef` is false
  // while an ask is in flight (armed the instant a new turn starts, in the same effect that watches
  // `status`) and flipped true the moment we snapshot — so an unrelated re-render at status "done"
  // (e.g. a query resolving) can't append the same turn twice. Starts true: an idle/reopened view has
  // no in-flight ask to commit.
  const committedRef = useRef(true);

  // Re-entrancy guard for the WHOLE runAsk (both the mint AND the open-thread continuation paths). A
  // REF, not a status check, because setState can't settle across a same-tick double submit — the
  // exact reason the mint path needs mintingRef. Set synchronously at runAsk entry; cleared when the
  // stream settles (the terminal-status effect below). Closes the synchronous double-Enter window on
  // the continuation path (the Composer busy gate blocks the realistic path; this closes the race).
  const askingRef = useRef(false);

  const {
    text, citations, status, start, stop, reset, embedderNote, retrievalNote,
    sources, gapNote, trace, errorMessage,
  } = useAskStream(brain.id, combinedBrainIds, model, activeConversationId ?? undefined);
  const streaming = status === "streaming";
  const [question, setQuestion] = useState("");
  // The last question asked (shown as the user's turn while the answer streams). Cleared when the
  // completed answer is snapshotted into `turns` (so the just-finished turn never double-renders).
  const [askedQuestion, setAskedQuestion] = useState("");
  // Session-local accumulating transcript: the COMPLETED turns of THIS visit, kept full-fidelity
  // (each turn keeps its own answer + Sources/trace/gap-note). Rendered between the durable prior turns
  // (a reopened thread) and the in-flight live answer, so follow-ups accumulate instead of erasing.
  const [turns, setTurns] = useState<Turn[]>([]);
  const scrollRef = useRef<HTMLDivElement>(null);
  // Stick-to-bottom, not yank: `atBottomRef` is the source of truth for "was the reader parked
  // at the bottom?" — captured from SCROLL events (user or programmatic scroll), NOT from content
  // growth. This is the crux: when streamed tokens grow the container, scrollHeight jumps while
  // scrollTop doesn't, so reading isNearBottom() in the content-growth effect would (wrongly) report
  // "not at bottom" exactly when we want to stay pinned. Reading a ref set by scroll events sidesteps
  // that: the ref only changes when the user actually scrolls. Starts true (a fresh view is at bottom).
  const atBottomRef = useRef(true);
  // Render-visible mirror that drives the "jump to latest" affordance (shown while streaming AND the
  // reader has scrolled up). Kept separate from the ref so updating it can't churn the scroll math.
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);

  const runAsk = async (q: string) => {
    // Whole-runAsk re-entrancy guard: a second submit that lands before this ask's stream has started
    // + settled (state can't re-render across a same-tick double-Enter) is IGNORED — otherwise the
    // continuation path would fire two overlapping start() calls (orphaned AbortController, interleaved
    // streams, a single commit). Checked synchronously so it's timing-robust; released when the stream
    // reaches a terminal status (the effect below). The mint path ALSO keeps mintingRef (it guards the
    // longer createConversation await window specifically), but askingRef covers both paths uniformly.
    if (askingRef.current) return;
    askingRef.current = true;
    // Submitting a question is an explicit "show me the answer" — re-pin to the bottom so the new
    // turn follows into view, even if the reader had scrolled up in the prior turn.
    atBottomRef.current = true;
    // Threaded by DEFAULT: the FIRST ask of a fresh view mints a conversation (titled from the
    // question) and threads THIS turn into it via start's override (the `activeConversationId` prop
    // hasn't re-rendered into the hook yet). Deferring the mint to first send keeps an abandoned
    // empty view out of history. Mint failure → fall back to a single-turn answer (never drop the
    // user's question).
    if (!activeConversationId) {
      // Re-entrancy guard: a second submit that lands while the mint is still in flight (the busy
      // gate hasn't committed, state hasn't settled) is IGNORED — otherwise it would mint a second
      // thread and/or fire an overlapping stream. Checked synchronously so it's timing-robust.
      if (mintingRef.current) return;
      mintingRef.current = true;
      setMinting(true);
      setAskedQuestion(q);
      committedRef.current = false;  // a new turn is beginning — arm the done→snapshot commit
      setQuestion("");
      try {
        const conv = await createConversation(brain.id, deriveTitle(q));
        setActiveConversationId(conv.id);
        qc.invalidateQueries({ queryKey: ["conversations", brain.id] });
        start(q, conv.id);
        return;
      } catch {
        // mint failed → still answer, just single-turn (never drop the user's question). askingRef is
        // released when this fallback stream reaches a terminal status (the effect below).
        start(q);
        return;
      } finally {
        mintingRef.current = false;
        setMinting(false);
      }
    }
    setAskedQuestion(q);
    committedRef.current = false;  // a new turn is beginning — arm the done→snapshot commit
    setQuestion("");
    start(q);
  };

  // Which URL `?c=` we've already auto-opened on mount/param-change, so the read-effect fires
  // openThread EXACTLY once per distinct c (never re-opening a thread we already restored, and never
  // firing for a conversation we minted ourselves — that path renders session turns, not the durable
  // transcript). Cleared on "New chat" so a later browser-Back to the same `?c=` can restore it again.
  const openedCRef = useRef<string | null>(null);

  // Open a thread from the history sidebar: thread subsequent asks into it and let the keyed
  // transcript query (above) load + render its durable turns. Clear any in-flight/prior live answer
  // AND this session's accumulated turns (the reopened thread's durable transcript replaces them);
  // the transcript is driven per conversationId key, so switching threads can't cross-render.
  const openThread = (conversationId: string) => {
    reset();
    setAskedQuestion("");
    setQuestion("");
    setTurns([]);
    committedRef.current = true;  // the reset()-cleared answer is not a fresh turn to commit
    setActiveConversationId(conversationId);   // subsequent asks thread into it
    setReopenedConversationId(conversationId); // AND load its durable transcript as prior turns
    // Force a FRESH transcript fetch at this deliberate reopen boundary. `staleTime: Infinity` freezes
    // the query so a mid-session background refetch can't fold just-persisted session turns back into
    // `priorMessages` (double-render) — but that same freeze means reopening a thread we'd viewed
    // earlier would otherwise serve STALE cache, missing follow-ups we sent this session (persisted
    // backend-side). Invalidating here refetches the true current transcript; it's safe precisely
    // because we just cleared session `turns`, so the refetched turns can't double-render.
    qc.invalidateQueries({ queryKey: ["conversation", conversationId] });
  };

  // Seed from Home's composer (?ask=…) — auto-run once, then strip the param so a refresh won't
  // re-fire. Guard with a ref so it fires exactly once per seed.
  const seededRef = useRef(false);
  useEffect(() => {
    const seed = searchParams.get("ask");
    if (seed && !seededRef.current) {
      seededRef.current = true;
      runAsk(seed);
      const next = new URLSearchParams(searchParams);
      next.delete("ask");
      setSearchParams(next, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  // Restore the conversation from the URL. The active conversation is reflected in `?c=`
  // (written by the effect below), so a remount — the exact case that used to drop the chat when you
  // navigated to a source and hit "Back to brain" — reads it back here and reopens the thread. Guarded
  // two ways so it never loops or double-opens:
  //   • `activeConversationId !== c` — skip when the URL already matches the live thread. This is what
  //     stops the write-effect's `?c=` (set right after a mint/reopen) from bouncing back into a
  //     redundant openThread that would load the durable transcript ON TOP OF the session `turns`
  //     (double-render). We only auto-open when the app has NO active conversation yet (a fresh mount).
  //   • `openedCRef` — fire exactly ONCE per distinct `c`, so a bare searchParams identity change (same
  //     `c`) before openThread's state settles can't re-trigger it. Cleared on "New chat" so a later
  //     browser-Back to the same `?c=` can restore it again.
  useEffect(() => {
    const c = searchParams.get("c");
    if (c && openedCRef.current !== c && activeConversationId !== c) {
      openedCRef.current = c;
      openThread(c);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  // Reflect the active conversation in the URL. Whenever a conversation becomes active (on
  // mint AND on reopen) write `?c=<id>`, PRESERVING `tab` (and anything else) and using replace so it
  // doesn't stack history entries. Only writes when the param actually differs from state — so it
  // can't loop with the read-effect above, and it never fights the `?ask=` seed strip (that runs at
  // mount before any conversation is active). Clearing `?c=` is handled explicitly in `newChat` (a
  // null active here just means "nothing to reflect yet" — e.g. the pre-mint landing — NOT "strip the
  // param", which would race the read-effect on a fresh `?c=` deep-link).
  useEffect(() => {
    if (!activeConversationId) return;
    if (searchParams.get("c") === activeConversationId) return;
    const next = new URLSearchParams(searchParams);
    next.set("c", activeConversationId);
    setSearchParams(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeConversationId]);

  // Escape stops an in-flight stream.
  useEffect(() => {
    if (!streaming) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") stop(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [streaming, stop]);

  // Terminal-status effect: when the in-flight ask settles (done/error/stopped) —
  //   (a) release the whole-runAsk re-entrancy guard so the next ask can start;
  //   (b) SNAPSHOT the finished turn into the session transcript, then clear `askedQuestion` in the
  //       SAME batched update. Because the live AnswerBlock is gated on `askedQuestion` (below), the
  //       answer moves ATOMICALLY from the live slot into `turns` — one render shows it live, the next
  //       shows it in `turns`, never both (no double-render) and never neither (no flash of nothing).
  // We commit on "done" AND on "stopped" WITH a partial answer — a stopped partial becomes a normal
  // completed turn (ChatGPT/Claude keep stopped partials; the user's question was already threaded +
  // persisted backend-side, so keeping it here matches what a reopen would show). We do NOT commit on
  // "error" (the error UI owns retry, keeping `askedQuestion` for it) nor on an EMPTY immediate stop
  // (no partial worth an empty turn — the question bubble simply stays until the next ask). The
  // `committedRef` guard (armed false at each `start`, flipped true here) makes the append fire
  // EXACTLY once per ask, even if an unrelated re-render re-runs this effect at a terminal status.
  useEffect(() => {
    const terminal = status === "done" || status === "error" || status === "stopped";
    if (!terminal) return;
    askingRef.current = false;
    if (committedRef.current) return;
    const keep = status === "done" || (status === "stopped" && !!text);
    if (!keep) return;
    committedRef.current = true;
    const q = askedQuestion;
    setTurns((prev) => [
      ...prev,
      { question: q, text, citations, sources, gapNote, trace, embedderNote, retrievalNote },
    ]);
    setAskedQuestion("");
    // Close the summarized-title loop: the backend generates the concise 1-liner title in
    // record_conversation_turn AFTER the first exchange completes, and every turn bumps updated_at.
    // Invalidate the conversations list on a real DONE so the docked rail + drawer refresh in-session
    // — the first-turn title upgrades from the provisional raw-query label to the summary right after
    // the answer lands, and the newest-first ordering re-sorts as turns accrue (no manual refetch /
    // window-refocus / reload needed). Gated inside the once-per-ask commit block (committedRef) AND
    // on status === "done" so it fires once on a genuine completion, never on every render nor on a
    // stopped/error terminal. Only touches the history list cache — the chat state machine
    // (activeConversationId/turns/mint/stick-to-bottom) is untouched.
    if (status === "done") {
      qc.invalidateQueries({ queryKey: ["conversations", brain.id] });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status]);

  // Stick-to-bottom, NOT yank-to-bottom: auto-scroll to the newest content ONLY when the reader
  // was already parked at (near) the bottom — read from `atBottomRef` (kept current by the scroll
  // listener below), NOT recomputed here (content growth would falsely read as "not at bottom"). A
  // reader who scrolled up — even mid-generation — stays exactly where they are as tokens stream in;
  // parked at the bottom, new tokens keep the view pinned. Optional-chained: jsdom doesn't implement
  // scrollTo, and this is a pure UX nicety — it must never throw.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || !atBottomRef.current) return;
    // INSTANT (not smooth) follow, deliberately: an answer grows the container in bursts (streamed
    // tokens, then the Sources/trace block on `done`). A smooth animation lags behind each burst, and
    // its own intermediate scroll events would read scrollTop < bottom and flip `atBottomRef` false
    // mid-flight — so the next burst wouldn't re-pin, leaving the view stranded above the newest
    // content. An instant jump lands exactly at the bottom each burst, so the follow stays locked.
    el.scrollTo?.({ top: el.scrollHeight });
  }, [text, status, priorMessages, turns]);

  // The single scroll listener: capture "is the reader at the bottom?" from ACTUAL scroll events
  // (user drag/wheel or a programmatic scrollTo) into `atBottomRef`, and drive the "jump to latest"
  // button (only offered while a stream is live AND the reader has scrolled away). It never moves the
  // scroll position — it only reads — so it can't fight the reader.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onScroll = () => {
      atBottomRef.current = isNearBottom(el);
      setShowJumpToLatest(streaming && !atBottomRef.current);
    };
    onScroll();
    el.addEventListener("scroll", onScroll);
    return () => el.removeEventListener("scroll", onScroll);
  }, [streaming]);

  // A reopened thread with saved turns shows its transcript even before a new live ask; so does a
  // session that's accumulated completed turns.
  const hasTurn = status !== "idle" || !!text || priorMessages.length > 0 || turns.length > 0;
  // "New chat" — back to a fresh surface. The NEXT ask mints a brand-new conversation (threaded by
  // default). Clearing activeConversationId disables the transcript query → the prior durable turns
  // clear automatically; we also clear this session's accumulated turns + the live answer. Shared by
  // the transcript-header "New chat" AND the sidebar's (there's no separate "arm" mode anymore —
  // threading is the default, and the mint is still deferred to first send so an abandoned fresh view
  // never litters history).
  const newChat = () => {
    reset();
    setAskedQuestion("");
    setQuestion("");
    setTurns([]);
    committedRef.current = true;  // no in-flight ask to commit after clearing
    setActiveConversationId(null);
    setReopenedConversationId(null);
    // Drop `?c=` from the URL so a refresh/Back doesn't restore the just-cleared thread —
    // preserving `tab` (and any other params). Reset the opened-guard so a later Back to a `?c=` we
    // had open can restore it again (openThread re-fires for that same c).
    openedCRef.current = null;
    if (searchParams.get("c")) {
      const next = new URLSearchParams(searchParams);
      next.delete("c");
      setSearchParams(next, { replace: true });
    }
  };

  // The MOBILE History button — opens the drawer. Shown ONLY below `lg` (`lg:hidden`): on desktop
  // the persistent docked rail replaces it, so a History button would be redundant there.
  const historyToggle = (
    <Button
      variant="ghost"
      size="sm"
      className="lg:hidden"
      onClick={() => setHistoryOpen(true)}
      aria-label="Chat history"
    >
      <History className="size-4" aria-hidden /> History
    </Button>
  );

  // Mobile shell: use dynamic-viewport height (dvh) not vh. On a phone `100vh` is the largest
  // viewport (URL bar retracted + no keyboard), so a vh-sized column pushes the sticky bottom composer
  // under the browser chrome / off-screen when the keyboard opens. `100dvh` tracks the CURRENT visible
  // viewport, keeping the composer reachable. On desktop dvh === vh, so the layout is byte-identical.
  // The 113px offset (Topbar 56 + tab strip ~57) is unchanged — the shell fixes above don't alter
  // either bar's height. Deeper keyboard/visualViewport handling is a follow-up; dvh is the main win.
  return (
    // Interact shell — a horizontal row: the persistent docked history rail (desktop, ≥ `lg`) +
    // the chat column. On mobile the rail is hidden (`lg:flex`) and the `Sheet` drawer (a portal,
    // outside this flow) covers history instead. The chat column keeps its own vertical layout
    // (scroll area + sticky bottom composer) and takes the remaining width; the existing
    // `max-w-[760px]` still centers the transcript within it.
    <div className="flex h-[calc(100dvh-113px)]">
      {/* Mobile (< `lg`): the drawer, opened by the History button. Portaled, so it's outside the
          flex row. */}
      <ThreadsSidebar
        brainId={brain.id}
        open={historyOpen}
        onOpenChange={setHistoryOpen}
        activeConversationId={activeConversationId}
        onSelect={openThread}
        onNewChat={newChat}
      />
      {/* Desktop (≥ `lg`): the persistent docked rail — the SAME shared list the drawer renders. */}
      <ChatHistoryRail
        brainId={brain.id}
        activeConversationId={activeConversationId}
        onSelect={openThread}
        onNewChat={newChat}
        collapsed={historyCollapsed}
        onCollapsedChange={setHistoryCollapsed}
      />
      {/* The chat column — its own flex-col (scroll area + sticky composer), taking the rest of the
          width. `min-w-0` lets it shrink beside the rail instead of overflowing. */}
      <div className="flex min-w-0 flex-1 flex-col">
      <div ref={scrollRef} data-testid="chat-scroll" className="flex-1 overflow-auto">
        <div className="mx-auto max-w-[760px] px-6 pb-3 pt-5">
          {hasTurn ? (
            <div className="flex flex-col gap-6">
              <div className="flex items-center justify-between">
                {historyToggle}
                <Button variant="ghost" size="sm" onClick={newChat}>
                  <Plus className="size-4" aria-hidden /> New chat
                </Button>
              </div>
              {/* The accumulating transcript, top→bottom:
                  1. Durable prior turns of a REOPENED thread (oldest-first, plain prose — the saved
                     message contract carries no provenance to replay).
                  2. This session's COMPLETED turns — each rendered full-fidelity (user bubble + the
                     answer in a done/static AnswerBlock, keeping its Sources/trace/gap-note).
                  3. The IN-FLIGHT turn: the just-asked question bubble + the live streaming answer.
                  FOLLOW-UP (future pass, not now): the just-finished answer re-runs AnswerBlock's
                  motion initial-fade when it moves live→turns (a small flicker) — de-animate a
                  committed turn (e.g. an `animate={false}` prop) to remove it. Also, this component is
                  getting large: a `useChatThreads` + `useStickToBottom` extraction would help. */}
              {priorMessages.map((m, i) => (
                <PriorTurn key={`prior-${i}`} message={m} originConversationId={activeConversationId ?? undefined} />
              ))}
              {turns.map((t, i) => (
                <Fragment key={`turn-${i}`}>
                  <div className="flex justify-end">
                    <div className="max-w-[80%] rounded-[14px_14px_4px_14px] border border-border bg-secondary px-3.5 py-2.5 text-[14.5px]">
                      {t.question}
                    </div>
                  </div>
                  <AnswerBlock
                    text={t.text}
                    streaming={false}
                    status="done"
                    errorMessage=""
                    embedderNote={t.embedderNote}
                    retrievalNote={t.retrievalNote}
                    citations={t.citations}
                    sources={t.sources}
                    gapNote={t.gapNote}
                    trace={t.trace}
                    onRetry={() => {}}
                    originConversationId={activeConversationId ?? undefined}
                  />
                </Fragment>
              ))}
              {askedQuestion && (
                <div className="flex justify-end">
                  <div className="max-w-[80%] rounded-[14px_14px_4px_14px] border border-border bg-secondary px-3.5 py-2.5 text-[14.5px]">
                    {askedQuestion}
                  </div>
                </div>
              )}
              {/* The live answer renders ONLY while THIS turn is in flight — i.e. `askedQuestion` is
                  set (it's cleared the instant the answer is snapshotted into `turns`). Gating on
                  `askedQuestion` is what makes the just-finished turn move ATOMICALLY from here into
                  the `turns` list above — one render shows it live, the next shows it in `turns`,
                  never both (no double-render) and never neither (no flash of nothing). */}
              {askedQuestion && (
                <AnswerBlock
                  text={text}
                  streaming={streaming}
                  status={status}
                  errorMessage={errorMessage}
                  embedderNote={embedderNote}
                  retrievalNote={retrievalNote}
                  citations={citations}
                  sources={sources}
                  gapNote={gapNote}
                  trace={trace}
                  onRetry={() => askedQuestion && runAsk(askedQuestion)}
                  originConversationId={activeConversationId ?? undefined}
                />
              )}
            </div>
          ) : (
            <InteractLanding brain={brain} onAsk={runAsk} onAddFiles={addFiles} onOpenHistory={() => setHistoryOpen(true)} busy={streaming || minting} />
          )}
        </div>
      </div>

      {/* Bottom composer — only in the transcript view; the empty landing renders its own at top.
          Once the user has asked (hasTurn), the animated typing placeholder must NOT return —
          the transcript composer is a clean textbox (the animation is for the truly-empty first
          state only). `staticPlaceholder` pins it to the plain placeholder. */}
      {hasTurn && (
        <div className="relative border-t border-border bg-background/80 backdrop-blur-md">
          {/* "Jump to latest" — appears only while a stream is running AND the reader has scrolled
              up (so they can catch up without fighting the stick-to-bottom rule). Scrolls to the
              bottom on click; disappears once caught up. Optional-chained for jsdom. */}
          {showJumpToLatest && (
            <button
              type="button"
              onClick={() => scrollRef.current?.scrollTo?.({ top: scrollRef.current.scrollHeight, behavior: "smooth" })}
              className="absolute -top-11 left-1/2 z-10 inline-flex -translate-x-1/2 items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1.5 text-[12.5px] text-ink-soft shadow-sm transition-colors hover:bg-surface-hover"
            >
              <ArrowDown className="size-3.5" aria-hidden /> Jump to latest
            </button>
          )}
          <div className="mx-auto max-w-[760px] px-6 pb-4 pt-3.5">
            <Composer
              value={question}
              onChange={setQuestion}
              onSubmit={runAsk}
              onAddFiles={addFiles}
              busy={streaming || minting}
              onStop={stop}
              staticPlaceholder
              placeholder={`Ask ${brain.name}…`}
              contextPills={<ChatBrainSelector activeBrainId={brain.id} />}
            />
            <p className="mt-2 text-center text-[11px] text-muted-foreground">
              Grounded in <span className="font-medium text-ink-soft">{brain.name}</span>
              {combinedBrainIds.length > 0 && ` +${combinedBrainIds.length} more`} · every answer
              shows its sources.
            </p>
          </div>
        </div>
      )}
      </div>
    </div>
  );
}

/** One durable turn of a reopened conversation. The user's turn mirrors the live-composer
 *  bubble; the ASSISTANT turn renders through the SAME `AnswerBlock` a live/session turn uses — in
 *  its static done mode (streaming=false, status="done") — so a reopened answer gets the identical
 *  provenance UI: clickable inline `[n]` (onCiteClick → scroll+flash the matching Sources row by
 *  citation number, scoped to THIS turn's own sources region) + the hotlinked SourcesBlock listing
 *  the originals. This is the bugfix + the intended unification: one shared
 *  answer-with-provenance renderer, so reopened and live turns can't drift.
 *
 *  The backend now returns `message.sources` per assistant turn (null for user turns AND legacy
 *  pre-migration rows). A null/empty sources list renders prose with inert `[n]` and NO empty
 *  "Sources (0)" block — AnswerBlock's `sources.length > 0` gate + SourcesBlock's null-on-empty
 *  handle that gracefully (today's behavior for a no-source answer). The saved transcript carries no
 *  trace/gap-note/citations to replay, so those are passed empty — AnswerBlock renders nothing for
 *  them (each affordance is data-gated). `originConversationId` threads down so a source opened from
 *  a reopened turn carries `?from=` for "Back to brain". */
function PriorTurn({ message, originConversationId }: { message: ConversationMessage; originConversationId?: string }) {
  if (message.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[80%] rounded-[14px_14px_4px_14px] border border-border bg-secondary px-3.5 py-2.5 text-[14.5px]">
          {message.text}
        </div>
      </div>
    );
  }
  return (
    <AnswerBlock
      text={message.text}
      streaming={false}
      status="done"
      errorMessage=""
      embedderNote=""
      retrievalNote=""
      citations={[]}
      sources={message.sources ?? []}
      gapNote=""
      trace={null}
      onRetry={() => {}}
      originConversationId={originConversationId}
    />
  );
}

/** The answer area — the cited streamed answer + the full provenance layer: the inline "how stoa
 *  found this" trace (expand/collapse, real stages + chunks + concepts), the answer
 *  prose, the gap-note, the hotlinked Sources block, and the flat citations. Every
 *  affordance renders only when there's REAL data behind it.
 *
 *  Exported so the inline-[n] → source scroll+flash integration can be prop-tested directly:
 *  AnswerBlock owns BOTH the answer Markdown (which renders clickable `[n]` markers) AND the
 *  Sources/Citations region below it, so it's the right place to coordinate the click→scroll. */
export function AnswerBlock({
  text, streaming, status, errorMessage, embedderNote, retrievalNote, citations,
  sources, gapNote, trace, onRetry, originConversationId,
}: {
  text: string;
  streaming: boolean;
  status: string;
  errorMessage: string;
  embedderNote: string;
  retrievalNote: string;
  citations: Citation[];
  sources: SourceProvenance[];
  gapNote: string;
  trace: RetrievalTrace | null;
  onRetry: () => void;
  // The conversation this answer belongs to. Threaded to SourcesBlock so a source opened from
  // here carries `?from=<id>`, letting SourceView's "Back to brain" return to THIS conversation
  // (`?c=<id>`) instead of a fresh empty chat. Undefined for a source-less / no-conversation render.
  originConversationId?: string;
}) {
  // The Sources/Citations region — the scroll target for inline `[n]` clicks. We query WITHIN this
  // subtree only (never the whole document) so an unrelated match elsewhere can't be hijacked.
  const sourcesRef = useRef<HTMLDivElement>(null);
  // The in-flight flash timer + the row it's flashing. Tracked so a rapid re-click clears the prior
  // timer before re-arming (a stale timer must not truncate the new pulse) and unmount can cancel it
  // (never fire classList.remove on a detached node).
  const flashTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const flashElRef = useRef<HTMLElement | null>(null);
  useEffect(() => () => { if (flashTimerRef.current) clearTimeout(flashTimerRef.current); }, []);

  // Clicking an inline `[n]` marker in the answer scrolls to — and briefly flashes — the Sources row
  // that backs citation number `n`. The marker fires the citation NUMBER, and SourcesBlock stamps
  // each row with `data-cite-n` = the citation number(s) it backs (NOT the row's visible ordinal),
  // so we match on `[data-cite-n~="n"]` (whitespace-separated "contains"). Every DOM call is
  // optional-chained: jsdom (tests) doesn't implement scroll/focus, and this is a pure UX nicety —
  // it must degrade to a no-op, never throw.
  const onCiteClick = (n: number) => {
    const region = sourcesRef.current;
    if (!region) return;
    // matchMedia is undefined in jsdom → treat as "motion allowed" (falsy).
    const prefersReducedMotion =
      window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
    const behavior = prefersReducedMotion ? "auto" : "smooth";
    // Escape `n` isn't needed — it's always a base-10 integer from the parsed marker.
    const el = region.querySelector<HTMLElement>(`[data-cite-n~="${n}"]`);
    if (el) {
      el.scrollIntoView?.({ behavior, block: "center" });
      // Focus the row so keyboard users land on it too — but only make a NON-focusable element
      // (a fallback <div>, tabIndex −1) programmatically focusable. The clickable rows are real
      // <button>s already in the tab order (tabIndex 0); adding tabindex="-1" would pull them OUT
      // of sequential Tab navigation. focus() works either way.
      if (el.tabIndex < 0) el.setAttribute("tabindex", "-1");
      el.focus?.();
      // Re-triggerable flash: cancel any in-flight timer + drop the class (on whatever row it was
      // on) so a rapid re-click restarts a full pulse instead of inheriting a truncated one.
      if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
      flashElRef.current?.classList.remove("cite-target-flash");
      el.classList.remove("cite-target-flash");
      // Force a reflow so removing→re-adding the class actually restarts the CSS animation.
      void el.offsetWidth;
      el.classList.add("cite-target-flash");
      flashElRef.current = el;
      flashTimerRef.current = setTimeout(() => {
        el.classList.remove("cite-target-flash");
        flashTimerRef.current = null;
        flashElRef.current = null;
      }, 1200);
      return;
    }
    // No matching row (the flat Citations fallback carries no data-cite-n, or a citation number
    // with no backing source) → gracefully scroll the whole region into view. Never a dead click.
    region.scrollIntoView?.({ behavior, block: "nearest" });
  };

  if (status === "error") {
    return (
      <div className="rounded-[var(--radius)] border border-destructive/40 bg-destructive-soft p-4">
        <p className="text-sm text-destructive">{errorMessage || "Something went wrong. Try again."}</p>
        <Button variant="secondary" size="sm" className="mt-3" onClick={onRetry}>Retry</Button>
      </div>
    );
  }
  const done = status === "done";
  return (
    <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }}>
      {/* The inline "how stoa found this" panel. Shown once the answer's done (the trace
          arrives with the done event). Expands in place to show the REAL stages + the actual
          retrieved chunks + traversed concepts (brain-labelled for multi-brain) — never faked. */}
      {done && (
        <InlineTrace trace={trace} retrievalNote={retrievalNote} sources={sources} />
      )}

      <Markdown onCiteClick={onCiteClick}>{text}</Markdown>
      {streaming && (
        <span className="ml-0.5 inline-block h-4 w-2 translate-y-0.5 bg-primary align-text-bottom dot-live" aria-hidden />
      )}

      {embedderNote && (
        <p className="mt-3 border-l-2 border-warn pl-2 text-xs text-muted-foreground">{embedderNote}</p>
      )}

      {/* Gap-note — surfaced inline when the graph flags stale/thin/conflicting coverage. */}
      <GapNote note={gapNote} />

      {/* Hotlinked Sources block — each opens the exact source+passage in stoa. Falls back to
          the flat citations list when the response carried no structured sources[]. Wrapped in the
          scroll-target region so an inline `[n]` click can scroll+flash the matching source row (or,
          in the flat-Citations fallback, scroll the region itself). */}
      <div ref={sourcesRef} data-testid="answer-sources-region">
        {sources.length > 0 ? (
          <SourcesBlock sources={sources} originConversationId={originConversationId} />
        ) : (
          <div className="mt-4">
            <Citations citations={citations} />
          </div>
        )}
      </div>
    </motion.div>
  );
}

/** The empty Interact landing — greeting + composer at the top (mirrors Home), a pending-review
 *  nudge if anything's awaiting review, starter prompts, and a compact "reach it anywhere" hint.
 *  A discreet "History" toggle (top-right) opens the threads sidebar so past chats are reachable
 *  from the fresh landing too — not just once a turn's on screen. */
function InteractLanding({ brain, onAsk, onAddFiles, onOpenHistory, busy }: { brain: Brain; onAsk: (q: string) => void; onAddFiles: (files: File[]) => void; onOpenHistory: () => void; busy?: boolean }) {
  const navigate = useNavigate();
  const edition = useHostingEdition();
  const pending = usePendingReviewCount(brain.id);
  const [q, setQ] = useState("");
  const goReview = () => navigate(`/brains/${brain.id}?tab=ingest`);

  return (
    <div className="pt-6">
      {/* Mobile-only History affordance on the empty landing — on desktop the persistent docked rail
          is already beside this landing, so the button is redundant there (`lg:hidden`). */}
      <div className="mb-1 flex justify-end lg:hidden">
        <Button variant="ghost" size="sm" onClick={onOpenHistory} aria-label="Chat history">
          <History className="size-4" aria-hidden /> History
        </Button>
      </div>
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35 }}
        className="mb-5 text-center"
      >
        <h1 className="font-display text-[30px] tracking-[-0.025em]">Ask {brain.name} anything.</h1>
        <p className="mx-auto mt-2 max-w-[460px] text-[14.5px] text-ink-soft">
          Every answer is grounded in your documents and cited to the source.
        </p>
      </motion.div>

      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.35, delay: 0.06 }}
      >
        <Composer
          autoFocus
          value={q}
          onChange={setQ}
          onSubmit={onAsk}
          onAddFiles={onAddFiles}
          busy={busy}
          placeholder={`Ask ${brain.name}…`}
          contextPills={<ChatBrainSelector activeBrainId={brain.id} />}
        />
        <p className="mt-2.5 text-center text-[11.5px] text-muted-foreground">
          Tip: add another brain to <span className="text-ink-soft">ask across several at once</span>.
        </p>
      </motion.div>

      {pending > 0 && (
        <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.16 }} className="mt-4 flex justify-center">
          <button
            onClick={goReview}
            className="inline-flex items-center gap-2.5 rounded-full border border-transparent bg-warn-soft px-4 py-2 text-[13px] text-ink-soft transition-colors hover:brightness-105"
          >
            <AlertTriangle className="size-3.5 text-warn" aria-hidden />
            {pending} file{pending === 1 ? "" : "s"} awaiting your review
            <span className="font-semibold text-primary">Review now →</span>
          </button>
        </motion.div>
      )}

      {/* The starter-suggestion chips were removed (they suggested generic prompts that
          didn't reflect real content). The composer's animated placeholder already teaches range. */}

      <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.26 }} className="mt-8 text-center">
        <div className="flex flex-wrap items-center justify-center gap-4">
          <LocationBadge location={edition} size="sm" />
        </div>
        <button
          onClick={() => navigate("/connect")}
          className="mt-3 inline-flex items-center gap-1.5 text-xs text-muted-foreground transition-colors hover:text-foreground"
        >
          <Terminal className="size-3" aria-hidden /> Or reach it from Claude, ChatGPT, your editor —
          <span className="text-secondary-brand">Connect stoa →</span>
        </button>
      </motion.div>
    </div>
  );
}
