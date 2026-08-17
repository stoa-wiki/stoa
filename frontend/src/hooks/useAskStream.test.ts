import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, act, waitFor } from "@testing-library/react";
import { useAskStream } from "./useAskStream";
import * as client from "../api/client";
import type { AskStreamHandlers } from "../api/types";

// A minimal SSE Response whose body streams the given raw text then closes. Enough for askStream's
// reader loop to consume, dispatch the events, and resolve.
function sseResponse(raw: string): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      c.enqueue(encoder.encode(raw));
      c.close();
    },
  });
  return { ok: true, status: 200, body } as unknown as Response;
}

describe("useAskStream — conversation_id threading (client body)", () => {
  beforeEach(() => {
    client.__resetCsrfCacheForTests();
    vi.restoreAllMocks();
  });

  // The wire contract: when a conversationId is set the POST body carries `conversation_id`; when
  // it's unset the field is OMITTED entirely (byte-identical to today's single-turn ask).
  it("includes conversation_id in the /ask/stream body when set", async () => {
    let sentBody: Record<string, unknown> = {};
    vi.spyOn(globalThis, "fetch").mockImplementation((async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = url.toString();
      if (u.includes("/auth/csrf")) {
        return { ok: true, json: async () => ({ csrf: "" }) } as unknown as Response;
      }
      sentBody = JSON.parse(String(init?.body ?? "{}"));
      return sseResponse('event: done\ndata: {"citations":[]}\n\n');
    }) as typeof fetch);

    await client.askStream(
      "b1",
      "hello?",
      { conversationId: "conv-42" },
      { onToken: () => {}, onDone: () => {} } as AskStreamHandlers,
    );

    expect(sentBody.conversation_id).toBe("conv-42");
  });

  it("OMITS conversation_id from the body when unset (byte-identical single-turn)", async () => {
    let sentBody: Record<string, unknown> = {};
    vi.spyOn(globalThis, "fetch").mockImplementation((async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = url.toString();
      if (u.includes("/auth/csrf")) {
        return { ok: true, json: async () => ({ csrf: "" }) } as unknown as Response;
      }
      sentBody = JSON.parse(String(init?.body ?? "{}"));
      return sseResponse('event: done\ndata: {"citations":[]}\n\n');
    }) as typeof fetch);

    await client.askStream(
      "b1",
      "hello?",
      {},
      { onToken: () => {}, onDone: () => {} } as AskStreamHandlers,
    );

    expect("conversation_id" in sentBody).toBe(false);
  });
});

describe("useAskStream — hook threads conversationId through to askStream", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("passes the conversationId param into askStream's opts when set", async () => {
    const spy = vi
      .spyOn(client, "askStream")
      .mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
        h.onToken("hi");
        h.onDone({ citations: [] });
      });

    const { result } = renderHook(() => useAskStream("b1", [], undefined, "conv-9"));
    await act(async () => {
      await result.current.start("q?");
    });

    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(spy.mock.calls[0][2]).toMatchObject({ conversationId: "conv-9" });
  });

  it("does NOT set conversationId when the param is undefined (unchanged path)", async () => {
    const spy = vi
      .spyOn(client, "askStream")
      .mockImplementation(async (_b, _q, _o, h: AskStreamHandlers) => {
        h.onToken("hi");
        h.onDone({ citations: [] });
      });

    const { result } = renderHook(() => useAskStream("b1", [], undefined));
    await act(async () => {
      await result.current.start("q?");
    });

    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(spy.mock.calls[0][2]?.conversationId).toBeUndefined();
  });
});
