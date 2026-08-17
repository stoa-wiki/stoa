import { useCallback, useRef, useState } from "react";
import { askStream } from "../api/client";
import type { Citation, RetrievalTrace, SourceProvenance } from "../api/types";

export type AskStatus = "idle" | "streaming" | "done" | "error" | "stopped";

// `conversationId`: when set, the streamed turn is threaded INTO that conversation — the
// backend persists it + regenerates the thread's working-context. When undefined the request body
// omits `conversation_id` entirely, so the single-turn behavior is byte-identical to before. Kept
// last + optional so every existing caller is unaffected.
export function useAskStream(
  brainId: string | null, alsoBrainIds: string[], model?: string, conversationId?: string,
) {
  const [text, setText] = useState("");
  const [citations, setCitations] = useState<Citation[]>([]);
  const [embedderNote, setEmbedderNote] = useState("");
  const [retrievalNote, setRetrievalNote] = useState("");
  // Provenance — the Source-keyed deep-links, the gap-note, and the retrieval trace.
  const [sources, setSources] = useState<SourceProvenance[]>([]);
  const [gapNote, setGapNote] = useState("");
  const [trace, setTrace] = useState<RetrievalTrace | null>(null);
  const [status, setStatus] = useState<AskStatus>("idle");
  const [errorMessage, setErrorMessage] = useState("");
  const controllerRef = useRef<AbortController | null>(null);

  // `conversationIdOverride` lets a caller thread THIS turn into a conversation whose id it just
  // minted the same tick (before the `conversationId` prop can re-render) — e.g. InteractTab's
  // deferred "new saved thread" mint. When omitted, the hook's `conversationId` prop is used (which
  // covers the "continue an already-open thread" and "ephemeral" cases).
  const start = useCallback(
    async (question: string, conversationIdOverride?: string) => {
      if (!brainId) return;
      const convId = conversationIdOverride !== undefined ? conversationIdOverride : conversationId;
      setText("");
      setCitations([]);
      setEmbedderNote("");
      setRetrievalNote("");
      setSources([]);
      setGapNote("");
      setTrace(null);
      setErrorMessage("");
      setStatus("streaming");
      const controller = new AbortController();
      controllerRef.current = controller;
      try {
        await askStream(
          // The trace is already computed by retrieve() on every ask — exposing it is free — and
          // transparency is stoa's north star, so we always request it (no toggle, no re-ask): the
          // "how stoa found this" drawer opens instantly with the REAL stages, never faked steps.
          // `conversationId` is threaded through only when set (client omits it otherwise → the
          // single-turn body is byte-identical to before).
          brainId, question, { alsoBrainIds, model, includeTrace: true, conversationId: convId },
          {
            onToken: (t) => setText((prev) => prev + t),
            onDone: (d) => {
              setCitations(d.citations);
              setEmbedderNote(d.embedderNote ?? "");
              setRetrievalNote(d.retrievalNote ?? "");
              setSources(d.sources ?? []);
              setGapNote(d.gapNote ?? "");
              setTrace(d.trace ?? null);
              setStatus("done");
            },
            onError: (message) => { setErrorMessage(message); setStatus("error"); },
            signal: controller.signal,
          },
        );
      } catch {
        setStatus(controller.signal.aborted ? "stopped" : "error");
      }
    },
    [brainId, alsoBrainIds, model, conversationId],
  );

  const stop = useCallback(() => {
    controllerRef.current?.abort();
    setStatus("stopped");
  }, []);

  // Clear back to a fresh, idle state (abort any in-flight stream first). Powers the Interact tab's
  // "New chat" — returns the view to its empty landing without a page reload.
  const reset = useCallback(() => {
    controllerRef.current?.abort();
    setText("");
    setCitations([]);
    setEmbedderNote("");
    setRetrievalNote("");
    setSources([]);
    setGapNote("");
    setTrace(null);
    setErrorMessage("");
    setStatus("idle");
  }, []);

  return {
    text, citations, embedderNote, retrievalNote, sources, gapNote, trace,
    status, errorMessage, start, stop, reset,
  };
}
