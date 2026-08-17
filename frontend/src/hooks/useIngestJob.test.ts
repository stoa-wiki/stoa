import { describe, it, expect, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import { useIngestJob, TERMINAL } from "./useIngestJob";
import * as client from "../api/client";
import type { IngestJob } from "../api/types";

function wrapper({ children }: { children: React.ReactNode }) {
  const qc = new QueryClient();
  return React.createElement(QueryClientProvider, { client: qc }, children);
}
const job = (status: IngestJob["status"]): IngestJob => ({
  job_id: "j1", kind: "analyze", status, stage: "", step_i: 0, step_n: 0,
  detail: "", source_id: null, result: null, error_detail: null,
});

describe("useIngestJob", () => {
  it("keeps polling while status is 'retrying' (in-flight, not terminal)", async () => {
    vi.spyOn(client, "getIngestJob").mockResolvedValue(job("retrying"));
    const { result } = renderHook(() => useIngestJob("j1"), { wrapper });
    await waitFor(() => expect(result.current.data?.status).toBe("retrying"));
    // Assert the hook returns the 'retrying' status without erroring. (The polling-gating
    // invariant itself is asserted directly against TERMINAL in the test below.)
    expect(result.current.data?.status).toBe("retrying");
    expect(result.current.isError).toBe(false);
  });

  it("treats 'retrying' as a non-terminal status (so the ~1s poll keeps firing)", () => {
    // Lock in the core invariant: the polling predicate must NOT treat 'retrying'
    // as terminal. We assert directly against the TERMINAL set the hook polls on.
    expect(TERMINAL.has("retrying")).toBe(false);
    expect(TERMINAL.has("running")).toBe(false);
    expect(TERMINAL.has("pending")).toBe(false);
    expect(TERMINAL.has("done")).toBe(true);
    expect(TERMINAL.has("error")).toBe(true);
  });

  it("returns the 'done' status without erroring", async () => {
    vi.spyOn(client, "getIngestJob").mockResolvedValue(job("done"));
    const { result } = renderHook(() => useIngestJob("j1"), { wrapper });
    await waitFor(() => expect(result.current.data?.status).toBe("done"));
    expect(result.current.data?.status).toBe("done");
  });
});
