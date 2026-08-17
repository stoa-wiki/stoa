import { describe, it, expect, vi, beforeEach } from "vitest";
import { listBrains, createBrain, ask, getIngestJob, commitSource, askStream, listIngestJobs, retryIngestJob, clearFinishedJobs, listAwaitingReview, ingestDocuments, listConversations, createConversation, getConversationMessages, deleteConversation, __resetCsrfCacheForTests } from "./client";
import type { AskStreamHandlers } from "./types";

function mockFetchOnce(body: unknown, ok = true, status = 200) {
  // Writes lazily fetch GET /api/auth/csrf first; route that to an empty token so the mock body
  // is what the actual API call sees. Any other URL gets the given body (the endpoint under test).
  return vi.fn().mockImplementation((url: string) =>
    Promise.resolve(
      typeof url === "string" && url.endsWith("/auth/csrf")
        ? { ok: true, status: 200, json: async () => ({ csrf: "" }) }
        : { ok, status, json: async () => body, clone: () => ({ json: async () => body }) },
    ));
}

// Pull the calls that aren't the CSRF pre-fetch, so a write test can assert on the real API call
// regardless of the lazy /auth/csrf probe that may precede it.
function apiCalls(f: ReturnType<typeof vi.fn>) {
  return f.mock.calls.filter((c) => !(typeof c[0] === "string" && c[0].endsWith("/auth/csrf")));
}

beforeEach(() => { vi.restoreAllMocks(); __resetCsrfCacheForTests(); });

describe("api client", () => {
  it("listBrains GETs /api/brains", async () => {
    const f = mockFetchOnce([{ id: "1", name: "A", description: "" }]);
    vi.stubGlobal("fetch", f);
    const brains = await listBrains();
    expect(f).toHaveBeenCalledWith("/api/brains", expect.objectContaining({ method: "GET" }));
    expect(brains[0].name).toBe("A");
  });

  it("createBrain POSTs name+description", async () => {
    const f = mockFetchOnce({ id: "1", name: "Work", description: "d" });
    vi.stubGlobal("fetch", f);
    const b = await createBrain("Work", "d");
    const [url, opts] = apiCalls(f)[0];
    expect(url).toBe("/api/brains");
    expect(opts.method).toBe("POST");
    expect(JSON.parse(opts.body)).toEqual({ name: "Work", description: "d" });
    expect(b.id).toBe("1");
  });

  it("ask POSTs question + combined brains + flags", async () => {
    const f = mockFetchOnce({ text: "answer [1]", citations: [{ n: 1, source_title: "notes.txt", ref: "chunk:x" }] });
    vi.stubGlobal("fetch", f);
    const a = await ask("b1", "q?", { alsoBrainIds: ["b2"], fileBack: true, title: "T" });
    const [url, opts] = apiCalls(f)[0];
    expect(url).toBe("/api/brains/b1/ask");
    expect(JSON.parse(opts.body)).toEqual({
      question: "q?", also_brain_ids: ["b2"], file_back: true, title: "T", include_trace: false,
    });
    expect(a.citations[0].n).toBe(1);
  });

  it("getIngestJob GETs /api/ingest-jobs/{id}", async () => {
    const f = mockFetchOnce({ job_id: "j1", kind: "analyze", status: "running", stage: "extract",
      step_i: 0, step_n: 0, detail: "", source_id: null, result: null, error_detail: null });
    vi.stubGlobal("fetch", f);
    const job = await getIngestJob("j1");
    expect(f).toHaveBeenCalledWith("/api/ingest-jobs/j1", expect.objectContaining({ method: "GET" }));
    expect(job.stage).toBe("extract");
  });

  it("commitSource POSTs excludes + merges and returns a job id", async () => {
    const f = mockFetchOnce({ job_id: "j2" });
    vi.stubGlobal("fetch", f);
    const accepted = await commitSource("s1", {
      excludeEntities: ["X"], excludeClaims: [], merges: { GBX: "n-sn" },
    });
    const [url, opts] = apiCalls(f)[0];
    expect(url).toBe("/api/sources/s1/commit");
    expect(JSON.parse(opts.body)).toEqual({
      exclude_entities: ["X"], exclude_claims: [], merges: { GBX: "n-sn" },
    });
    expect(accepted.job_id).toBe("j2");
  });

  it("commitSource defaults merges to an empty object", async () => {
    const f = mockFetchOnce({ job_id: "j2" });
    vi.stubGlobal("fetch", f);
    await commitSource("s1", { excludeEntities: [], excludeClaims: [] });
    const [, opts] = apiCalls(f)[0];
    expect(JSON.parse(opts.body).merges).toEqual({});
  });

  it("commitSource sends description only when provided", async () => {
    const f = mockFetchOnce({ job_id: "j2" });
    vi.stubGlobal("fetch", f);
    await commitSource("s1", { description: "Edited summary" });
    expect(JSON.parse(apiCalls(f)[0][1].body).description).toBe("Edited summary");

    __resetCsrfCacheForTests();
    const g = mockFetchOnce({ job_id: "j3" });
    vi.stubGlobal("fetch", g);
    await commitSource("s1", { excludeEntities: [] });
    expect("description" in JSON.parse(apiCalls(g)[0][1].body)).toBe(false);
  });

  it("ingestDocuments posts files + descriptions + batch_context + review", async () => {
    const f = mockFetchOnce({ job_ids: ["j1", "j2"] }, true, 202);
    vi.stubGlobal("fetch", f);
    const f1 = new File(["a"], "a.txt", { type: "text/plain" });
    const f2 = new File(["b"], "b.txt", { type: "text/plain" });
    const res = await ingestDocuments("b1", [f1, f2], {
      descriptions: ["", "Bob bio"], batchContext: "Team docs", denoise: true, review: true,
    });
    expect(res.job_ids).toEqual(["j1", "j2"]);
    const [url, init] = apiCalls(f)[0];
    expect(url).toBe("/api/brains/b1/sources");
    const body = (init as RequestInit).body as FormData;
    expect(body.getAll("files").length).toBe(2);
    expect(body.get("descriptions")).toBe(JSON.stringify(["", "Bob bio"]));
    expect(body.get("batch_context")).toBe("Team docs");
    expect(body.get("review")).toBe("true");
  });

  it("listIngestJobs GETs /api/brains/{id}/ingest-jobs", async () => {
    const f = mockFetchOnce([{ job_id: "j1", kind: "analyze", status: "error", stage: "",
      step_i: 0, step_n: 0, detail: "", source_id: null, result: null, error_detail: "boom",
      is_retryable: true }]);
    vi.stubGlobal("fetch", f);
    const jobs = await listIngestJobs("b1");
    expect(f).toHaveBeenCalledWith("/api/brains/b1/ingest-jobs", expect.objectContaining({ method: "GET" }));
    expect(jobs[0].is_retryable).toBe(true);
    expect(jobs[0].status).toBe("error");
  });

  it("retryIngestJob POSTs /api/ingest-jobs/{id}/retry", async () => {
    const f = mockFetchOnce({ job_id: "j1", kind: "analyze", status: "pending", stage: "",
      step_i: 0, step_n: 0, detail: "", source_id: null, result: null, error_detail: null,
      is_retryable: false });
    vi.stubGlobal("fetch", f);
    const job = await retryIngestJob("j1");
    expect(f).toHaveBeenCalledWith("/api/ingest-jobs/j1/retry", expect.objectContaining({ method: "POST" }));
    expect(job.status).toBe("pending");
  });

  it("clearFinishedJobs POSTs /api/brains/{id}/ingest-jobs/clear and returns the count", async () => {
    const f = mockFetchOnce({ cleared: 3 });
    vi.stubGlobal("fetch", f);
    const res = await clearFinishedJobs("b1");
    expect(f).toHaveBeenCalledWith("/api/brains/b1/ingest-jobs/clear", expect.objectContaining({ method: "POST" }));
    expect(res.cleared).toBe(3);
  });

  it("listAwaitingReview GETs /api/brains/{id}/awaiting-review", async () => {
    const f = mockFetchOnce([{ source_id: "s1", title: "meeting.txt", created_at: "2026-06-23T00:00:00Z" }]);
    vi.stubGlobal("fetch", f);
    const items = await listAwaitingReview("b1");
    expect(f).toHaveBeenCalledWith("/api/brains/b1/awaiting-review", expect.objectContaining({ method: "GET" }));
    expect(items[0].source_id).toBe("s1");
    expect(items[0].title).toBe("meeting.txt");
  });

  it("throws on non-ok response", async () => {
    vi.stubGlobal("fetch", mockFetchOnce({ detail: "nope" }, false, 404));
    await expect(listBrains()).rejects.toThrow();
  });

  // --- Conversations ----------------------------------------------------

  it("listConversations GETs /api/brains/{id}/conversations", async () => {
    const f = mockFetchOnce([
      { id: "c2", title: "Newer", updated_at: "2026-07-24T10:00:00Z" },
      { id: "c1", title: "Older", updated_at: "2026-07-23T10:00:00Z" },
    ]);
    vi.stubGlobal("fetch", f);
    const convs = await listConversations("b1");
    expect(f).toHaveBeenCalledWith("/api/brains/b1/conversations", expect.objectContaining({ method: "GET" }));
    expect(convs[0].id).toBe("c2");
    expect(convs[0].title).toBe("Newer");
  });

  it("createConversation POSTs an optional title to /api/brains/{id}/conversations", async () => {
    const f = mockFetchOnce({ id: "c9", title: "Roadmap", updated_at: "2026-07-24T10:00:00Z" });
    vi.stubGlobal("fetch", f);
    const conv = await createConversation("b1", "Roadmap");
    const [url, opts] = apiCalls(f)[0];
    expect(url).toBe("/api/brains/b1/conversations");
    expect(opts.method).toBe("POST");
    expect(JSON.parse(opts.body)).toEqual({ title: "Roadmap" });
    expect(conv.id).toBe("c9");
  });

  it("createConversation sends title only when provided", async () => {
    const f = mockFetchOnce({ id: "c9", title: "", updated_at: "2026-07-24T10:00:00Z" });
    vi.stubGlobal("fetch", f);
    await createConversation("b1");
    expect("title" in JSON.parse(apiCalls(f)[0][1].body)).toBe(false);
  });

  it("getConversationMessages GETs /api/conversations/{id}/messages", async () => {
    const f = mockFetchOnce({
      conversation: { id: "c1", title: "Q3", updated_at: "2026-07-24T10:00:00Z" },
      messages: [
        { role: "user", text: "What did we decide?", created_at: "2026-07-24T09:00:00Z" },
        { role: "assistant", text: "Pricing sign-off [1].", created_at: "2026-07-24T09:00:05Z" },
      ],
    });
    vi.stubGlobal("fetch", f);
    const res = await getConversationMessages("c1");
    expect(f).toHaveBeenCalledWith("/api/conversations/c1/messages", expect.objectContaining({ method: "GET" }));
    expect(res.conversation.title).toBe("Q3");
    expect(res.messages).toHaveLength(2);
    expect(res.messages[0].role).toBe("user");
    expect(res.messages[1].role).toBe("assistant");
  });

  it("deleteConversation DELETEs /api/conversations/{id}", async () => {
    // 204 No Content — no JSON body; the client must not choke parsing it.
    const f = vi.fn().mockImplementation((url: string) =>
      Promise.resolve(
        String(url).endsWith("/auth/csrf")
          ? { ok: true, status: 200, json: async () => ({ csrf: "" }) }
          : { ok: true, status: 204, json: async () => { throw new Error("no body"); } },
      ));
    vi.stubGlobal("fetch", f);
    await expect(deleteConversation("c1")).resolves.toBeUndefined();
    const [url, opts] = apiCalls(f)[0];
    expect(url).toBe("/api/conversations/c1");
    expect(opts.method).toBe("DELETE");
  });

  it("attaches X-CSRF-Token on a write, fetched from /api/auth/csrf", async () => {
    // The CSRF pre-fetch returns a real token; the write must then echo it in X-CSRF-Token.
    const f = vi.fn().mockImplementation((url: string) =>
      Promise.resolve(
        url.endsWith("/auth/csrf")
          ? { ok: true, status: 200, json: async () => ({ csrf: "tok-123" }) }
          : { ok: true, status: 201, json: async () => ({ id: "1", name: "W", description: "" }) },
      ));
    vi.stubGlobal("fetch", f);
    await createBrain("W");
    // The CSRF endpoint was consulted...
    expect(f.mock.calls.some((c) => String(c[0]).endsWith("/api/auth/csrf"))).toBe(true);
    // ...and the token rode the write request's header.
    const [, opts] = apiCalls(f)[0];
    expect((opts.headers as Record<string, string>)["X-CSRF-Token"]).toBe("tok-123");
  });

  it("does NOT attach X-CSRF-Token on a GET (reads are CSRF-exempt)", async () => {
    const f = mockFetchOnce([]);
    vi.stubGlobal("fetch", f);
    await listBrains();
    // No CSRF pre-fetch, no header on the read.
    expect(f.mock.calls.some((c) => String(c[0]).endsWith("/auth/csrf"))).toBe(false);
    const [, opts] = f.mock.calls[0];
    expect((opts.headers as Record<string, string> | undefined)?.["X-CSRF-Token"]).toBeUndefined();
  });

  it("on 401 bounces to /api/auth/login with the current path as ?next", async () => {
    // Mock window.location: capture assign() + provide a current path/search.
    const assign = vi.fn();
    const orig = window.location;
    // @ts-expect-error override read-only location for the test
    delete window.location;
    // @ts-expect-error minimal stub
    window.location = { assign, pathname: "/brains/abc", search: "?upload=1", origin: "http://x" };

    const f = vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({}) });
    vi.stubGlobal("fetch", f);

    try {
      await expect(listBrains()).rejects.toThrow(/unauthenticated/);
      expect(assign).toHaveBeenCalledWith(
        "/api/auth/login?next=" + encodeURIComponent("/brains/abc?upload=1"));
    } finally {
      // Restore even if an assertion throws, so the stubbed location can't leak into sibling tests.
      // @ts-expect-error restore
      window.location = orig;
    }
  });

  it("refreshes the token and retries once on a CSRF 403", async () => {
    // First write is rejected as a stale-token CSRF 403; the client drops the cache, re-fetches a
    // fresh token, and retries — the retry succeeds.
    let csrfHits = 0;
    let writeHits = 0;
    const f = vi.fn().mockImplementation((url: string) => {
      if (String(url).endsWith("/auth/csrf")) {
        csrfHits += 1;
        return Promise.resolve({ ok: true, status: 200, json: async () => ({ csrf: `t${csrfHits}` }) });
      }
      writeHits += 1;
      if (writeHits === 1) {
        const body = { detail: "CSRF: missing/invalid token" };
        return Promise.resolve({ ok: false, status: 403, json: async () => body,
          clone: () => ({ json: async () => body }) });
      }
      return Promise.resolve({ ok: true, status: 201, json: async () => ({ id: "1", name: "W", description: "" }) });
    });
    vi.stubGlobal("fetch", f);
    const b = await createBrain("W");
    expect(b.id).toBe("1");
    expect(writeHits).toBe(2);            // retried once
    expect(csrfHits).toBe(2);             // re-fetched a fresh token before the retry
    // The retry carried the refreshed token.
    expect((apiCalls(f)[1][1].headers as Record<string, string>)["X-CSRF-Token"]).toBe("t2");
  });
});

// Build a mock Response whose body streams the given SSE text in the given chunk slices.
// json() answers the CSRF pre-fetch (writes lazily probe GET /api/auth/csrf first).
function sseResponse(chunks: string[]) {
  const enc = new TextEncoder();
  let i = 0;
  return {
    ok: true,
    status: 200,
    json: async () => ({ csrf: "" }),
    body: {
      getReader: () => ({
        read: async () =>
          i < chunks.length
            ? { done: false, value: enc.encode(chunks[i++]) }
            : { done: true, value: undefined },
      }),
    },
  };
}

// The stream call, skipping the /auth/csrf pre-fetch.
function streamCall(f: ReturnType<typeof vi.fn>) {
  return f.mock.calls.find((c) => typeof c[0] === "string" && c[0].endsWith("/ask/stream"));
}

describe("askStream", () => {
  it("parses token events then a done event with citations", async () => {
    const f = vi.fn().mockResolvedValue(sseResponse([
      'event: token\ndata: {"t":"Hello "}\n\n',
      'event: token\ndata: {"t":"world [1]."}\n\n',
      'event: done\ndata: {"citations":[{"n":1,"source_title":"notes.txt","ref":"chunk:x"}]}\n\n',
    ]));
    vi.stubGlobal("fetch", f);

    const tokens: string[] = [];
    let cites: unknown = null;
    await askStream("b1", "hi?", {}, {
      onToken: (t) => tokens.push(t),
      onDone: (d) => { cites = d.citations; },
    });

    expect(tokens).toEqual(["Hello ", "world [1]."]);
    expect(cites).toEqual([{ n: 1, source_title: "notes.txt", ref: "chunk:x" }]);
    const [url, opts] = streamCall(f)!;
    expect(url).toBe("/api/brains/b1/ask/stream");
    expect(JSON.parse(opts.body).question).toBe("hi?");
  });

  it("delivers retrieval_note from the done event to onDone", async () => {
    const f = vi.fn().mockResolvedValue(sseResponse([
      'event: token\ndata: {"t":"hi"}\n\n',
      'event: done\ndata: {"citations":[],"embedder_note":"","retrieval_note":"reranked (local)"}\n\n',
    ]));
    vi.stubGlobal("fetch", f);
    let rnote = "";
    await askStream("b1", "q", {}, {
      onToken: () => {},
      onDone: (d) => { rnote = d.retrievalNote ?? ""; },
    });
    expect(rnote).toBe("reranked (local)");
  });

  it("delivers sources[], gap_note and trace from the done event to onDone", async () => {
    const done = {
      citations: [{ n: 1, source_title: "memo.txt", ref: "chunk:x" }],
      embedder_note: "", retrieval_note: "hybrid + reranked (local)",
      sources: [{ n: [1], source_id: "s1", source_title: "memo.txt", brain_id: "b1",
                  stoa_url: "https://demo.example.com/brains/b1/sources/s1#passage-0" }],
      gap_note: "One area looks thinly covered.",
      trace: { stages: [{ name: "vector", ran: true, detail: "" }], seed_source_ids: ["s1"],
               context_source_ids: ["s1"], graph_depth: 1 },
    };
    const f = vi.fn().mockResolvedValue(sseResponse([
      `event: done\ndata: ${JSON.stringify(done)}\n\n`,
    ]));
    vi.stubGlobal("fetch", f);
    let got: Parameters<AskStreamHandlers["onDone"]>[0] | null = null;
    await askStream("b1", "q", {}, { onToken: () => {}, onDone: (d) => { got = d; } });
    expect(got!.sources![0].stoa_url).toContain("/brains/b1/sources/s1#passage-0");
    expect(got!.gapNote).toBe("One area looks thinly covered.");
    expect(got!.trace!.stages[0].name).toBe("vector");
  });

  it("sends include_trace when requested", async () => {
    const f = vi.fn().mockResolvedValue(sseResponse(['event: done\ndata: {"citations":[]}\n\n']));
    vi.stubGlobal("fetch", f);
    await askStream("b1", "q", { includeTrace: true }, { onToken: () => {}, onDone: () => {} });
    const [, opts] = streamCall(f)!;
    expect(JSON.parse(opts.body).include_trace).toBe(true);
  });

  it("reassembles an event split across read() chunks", async () => {
    const f = vi.fn().mockResolvedValue(sseResponse([
      'event: token\nda',                 // event split mid-line
      'ta: {"t":"hi"}\n\n',
      'event: done\ndata: {"citations":[]}\n\n',
    ]));
    vi.stubGlobal("fetch", f);
    const tokens: string[] = [];
    await askStream("b1", "q", {}, { onToken: (t) => tokens.push(t), onDone: () => {} });
    expect(tokens).toEqual(["hi"]);
  });

  it("invokes onError on an error event", async () => {
    const f = vi.fn().mockResolvedValue(sseResponse([
      'event: error\ndata: {"message":"boom"}\n\n',
    ]));
    vi.stubGlobal("fetch", f);
    let msg = "";
    await askStream("b1", "q", {}, {
      onToken: () => {}, onDone: () => {}, onError: (m) => { msg = m; },
    });
    expect(msg).toBe("boom");
  });

  it("flushes a final event that lacks trailing newlines", async () => {
    const f = vi.fn().mockResolvedValue(sseResponse([
      'event: token\ndata: {"t":"hi"}\n\n',
      'event: done\ndata: {"citations":[]}',   // no trailing \n\n
    ]));
    vi.stubGlobal("fetch", f);
    const tokens: string[] = [];
    let done = false;
    await askStream("b1", "q", {}, {
      onToken: (t) => tokens.push(t), onDone: () => { done = true; },
    });
    expect(tokens).toEqual(["hi"]);
    expect(done).toBe(true);
  });
});
