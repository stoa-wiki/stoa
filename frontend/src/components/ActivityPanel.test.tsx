import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import { ActivityPanel } from "./ActivityPanel";
import * as client from "../api/client";
import type { AwaitingReview, IngestJob } from "../api/types";

function wrap(ui: React.ReactNode) {
  return render(React.createElement(QueryClientProvider, { client: new QueryClient() }, ui));
}
const j = (o: Partial<IngestJob>): IngestJob => ({
  job_id: "j1", kind: "analyze", status: "running", stage: "", step_i: 0, step_n: 0,
  detail: "", source_id: null, result: null, error_detail: null, is_retryable: false, title: "", ...o,
});
const committed = { source_id: "S", committed: true, new_entities: 0, updated_entities: 0,
  new_claims: 0, contradictions: 0, pages_written: 0 };
const staged = { ...committed, committed: false };
function seedAwaiting(items: AwaitingReview[] = []) {
  vi.spyOn(client, "listAwaitingReview").mockResolvedValue(items);
}
beforeEach(() => vi.restoreAllMocks());

describe("ActivityPanel (file-centric)", () => {
  it("header present", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([j({ status: "running", title: "x.txt" })]);
    seedAwaiting();
    wrap(<ActivityPanel brainId="b1" />);
    expect(await screen.findByText(/ingestion activity/i)).toBeInTheDocument();
  });

  it("#B5 — shows an immediate analyzing bridge when justDispatched, before any real job row exists", async () => {
    // The runner hasn't inserted a job yet → listIngestJobs returns []. Without the bridge the panel
    // would be invisible; with justDispatched it shows an analyzing row + the stage checklist at once.
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    seedAwaiting();
    wrap(<ActivityPanel brainId="b1" justDispatched dispatchedFiles={["q3.pdf"]} dispatchedReview />);
    expect(await screen.findByTestId("analyzing-bridge")).toBeInTheDocument();
    expect(screen.getByText(/analyzing q3\.pdf…/i)).toBeInTheDocument();
    // the per-stage checklist is present (the pipeline visualization, immediately)
    expect(screen.getByText(/converting document to markdown/i)).toBeInTheDocument();
  });

  it("#B5 — the bridge yields to the REAL analyzing row once a job appears (no duplicate)", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([
      j({ job_id: "a", kind: "analyze", status: "running", source_id: "S", title: "q3.pdf",
          stage: "extract", step_i: 1, step_n: 3, review: true }),
    ]);
    seedAwaiting();
    wrap(<ActivityPanel brainId="b1" justDispatched dispatchedFiles={["q3.pdf"]} dispatchedReview />);
    // Once the real analyzing row's data has loaded, the synthetic bridge is suppressed (a real
    // analyzing row exists) — no duplicate. (The bridge may show for the first paint before the
    // ingest-jobs query resolves; it yields as soon as the real row lands.)
    await screen.findByText(/analyzing q3\.pdf…/i);
    await waitFor(() => expect(screen.queryByTestId("analyzing-bridge")).not.toBeInTheDocument());
  });

  it("an analyzing file shows the per-stage progress checklist", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([
      j({ job_id: "a", kind: "analyze", status: "running", source_id: "S", title: "deck.pptx",
          stage: "extract", step_i: 2, step_n: 5,
          detail: "extracting · via claude-opus-4-8", review: true }),
    ]);
    seedAwaiting();
    wrap(<ActivityPanel brainId="b1" />);
    // the row label plus the restored stage checklist (an earlier + the active stage)
    expect(await screen.findByText(/analyzing deck\.pptx…/i)).toBeInTheDocument();
    expect(screen.getByText(/converting document to markdown/i)).toBeInTheDocument();
    expect(screen.getByText(/extracting entities/i)).toBeInTheDocument();
  });

  it("auto-saved file reads 'Saved {file}' (not 'Analyzed')", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue(
      [j({ job_id: "a", status: "done", source_id: "S", title: "q3.pdf", result: committed })]);
    seedAwaiting();
    wrap(<ActivityPanel brainId="b1" />);
    expect(await screen.findByText(/saved q3\.pdf/i)).toBeInTheDocument();
    expect(screen.queryByText(/analyzed/i)).not.toBeInTheDocument();
  });

  it("reviewed file shows a SINGLE Saved row (analyze+commit collapsed)", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([
      j({ job_id: "a", kind: "analyze", status: "done", source_id: "S", title: "deck.pptx", result: staged }),
      j({ job_id: "c", kind: "commit", status: "done", source_id: "S", result: committed }),
    ]);
    seedAwaiting();
    wrap(<ActivityPanel brainId="b1" />);
    const saved = await screen.findAllByText(/saved deck\.pptx/i);
    expect(saved).toHaveLength(1);
  });

  it("awaiting-review row offers Review and Discard", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    seedAwaiting([{ source_id: "S9", title: "orphan.txt", created_at: "" }]);
    const onResume = vi.fn();
    const onDiscard = vi.fn();
    wrap(<ActivityPanel brainId="b1" onResumeReview={onResume} onDiscardReview={onDiscard} />);
    await userEvent.click(await screen.findByRole("button", { name: /review/i }));
    expect(onResume).toHaveBeenCalledWith("S9");
    await userEvent.click(screen.getByRole("button", { name: /discard/i }));
    expect(onDiscard).toHaveBeenCalledWith("S9", "orphan.txt");
  });

  it("errored file shows '{file}: {message}' and Retry", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue(
      [j({ job_id: "a", status: "error", source_id: "S", title: "scan.pdf",
           error_detail: "Couldn't read this file.", is_retryable: true })]);
    seedAwaiting();
    const retry = vi.spyOn(client, "retryIngestJob").mockResolvedValue(j({ status: "pending" }));
    wrap(<ActivityPanel brainId="b1" />);
    expect(await screen.findByText(/scan\.pdf: couldn't read this file/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(retry).toHaveBeenCalledWith("a");
  });

  it("'Clear completed' shows when a terminal row exists and clears", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue(
      [j({ job_id: "a", status: "done", source_id: "S", title: "q3.pdf", result: committed })]);
    seedAwaiting();
    const clearSpy = vi.spyOn(client, "clearFinishedJobs").mockResolvedValue({ cleared: 1 });
    wrap(<ActivityPanel brainId="b1" />);
    await userEvent.click(await screen.findByRole("button", { name: /clear completed/i }));
    expect(clearSpy).toHaveBeenCalledWith("b1");
  });

  it("no 'Clear completed' when only in-flight rows", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([j({ job_id: "a", status: "running", title: "x.txt", source_id: "S" })]);
    seedAwaiting();
    wrap(<ActivityPanel brainId="b1" />);
    expect(await screen.findByText(/ingestion activity/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /clear completed/i })).not.toBeInTheDocument();
  });

  it("renders nothing when no jobs and no awaiting reviews", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    seedAwaiting();
    const { container } = wrap(<ActivityPanel brainId="b1" />);
    await new Promise((r) => setTimeout(r, 0));
    expect(container.textContent).toBe("");
  });

  it("retrying one errored file does not disable Retry on another", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([
      j({ job_id: "a", status: "error", source_id: "S1", title: "one.pdf", error_detail: "x", is_retryable: true }),
      j({ job_id: "b", status: "error", source_id: "S2", title: "two.pdf", error_detail: "y", is_retryable: true }),
    ]);
    seedAwaiting();
    // a never-resolving retry so isPending stays true after the click
    vi.spyOn(client, "retryIngestJob").mockImplementation(() => new Promise(() => {}));
    wrap(<ActivityPanel brainId="b1" />);
    const retryButtons = await screen.findAllByRole("button", { name: /retry/i });
    expect(retryButtons).toHaveLength(2);
    await userEvent.click(retryButtons[0]);
    // the OTHER row's retry stays enabled
    const after = screen.getAllByRole("button", { name: /retry/i });
    expect(after[1]).not.toBeDisabled();
  });

  it("does not offer the review already open (activeReviewSourceId filtered out)", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    seedAwaiting([{ source_id: "S9", title: "open.txt", created_at: "" }]);
    const { container } = wrap(
      <ActivityPanel brainId="b1" onResumeReview={vi.fn()} onDiscardReview={vi.fn()} activeReviewSourceId="S9" />);
    await new Promise((r) => setTimeout(r, 0));
    expect(container.textContent).toBe(""); // only awaiting item filtered → renders null
  });
});
