import { describe, it, expect } from "vitest";
import { buildFileRows } from "./activityRows";
import type { AwaitingReview, IngestJob } from "../api/types";

const j = (o: Partial<IngestJob>): IngestJob => ({
  job_id: "j", kind: "analyze", status: "running", stage: "", step_i: 0, step_n: 0,
  detail: "", source_id: null, result: null, error_detail: null, is_retryable: false, title: "", ...o,
});
const committedResult = { source_id: "S", committed: true, new_entities: 0, updated_entities: 0,
  new_claims: 0, contradictions: 0, pages_written: 0 };
const stagedResult = { ...committedResult, committed: false };

describe("buildFileRows", () => {
  it("auto-mode: a done analyze with committed=true is one Saved row titled from the file", () => {
    const rows = buildFileRows(
      [j({ job_id: "a", kind: "analyze", status: "done", source_id: "S", title: "q3.pdf", result: committedResult })],
      []);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ sourceId: "S", title: "q3.pdf", status: "saved" });
  });

  it("review-mode: analyze(done,committed=false) + commit(done) collapse to ONE Saved row", () => {
    const rows = buildFileRows([
      j({ job_id: "a", kind: "analyze", status: "done", source_id: "S", title: "deck.pptx", result: stagedResult }),
      j({ job_id: "c", kind: "commit", status: "done", source_id: "S", title: "", result: committedResult }),
    ], []);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ sourceId: "S", title: "deck.pptx", status: "saved" });
  });

  it("a running commit is 'saving'", () => {
    const rows = buildFileRows([
      j({ job_id: "a", kind: "analyze", status: "done", source_id: "S", title: "deck.pptx", result: stagedResult }),
      j({ job_id: "c", kind: "commit", status: "running", source_id: "S" }),
    ], []);
    expect(rows[0]).toMatchObject({ title: "deck.pptx", status: "saving" });
  });

  it("a staged source (analyze done, committed=false, in awaiting) is 'awaiting_review'", () => {
    const rows = buildFileRows(
      [j({ job_id: "a", kind: "analyze", status: "done", source_id: "S", title: "notes.txt", result: stagedResult })],
      [{ source_id: "S", title: "notes.txt", created_at: "" } as AwaitingReview]);
    expect(rows[0]).toMatchObject({ sourceId: "S", title: "notes.txt", status: "awaiting_review" });
  });

  it("an awaiting-review orphan with no jobs still produces an awaiting_review row", () => {
    const rows = buildFileRows([], [{ source_id: "S9", title: "orphan.txt", created_at: "" } as AwaitingReview]);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ sourceId: "S9", title: "orphan.txt", status: "awaiting_review" });
  });

  it("an errored job is an 'error' row carrying the message + retry id", () => {
    const rows = buildFileRows(
      [j({ job_id: "a", kind: "analyze", status: "error", source_id: "S", title: "scan.pdf",
           error_detail: "Couldn't read this file.", is_retryable: true })],
      []);
    expect(rows[0]).toMatchObject({ title: "scan.pdf", status: "error",
      detail: "Couldn't read this file.", retryJobId: "a", isRetryable: true });
  });

  it("a pending analyze with null source_id is 'queued', keyed by job id", () => {
    const rows = buildFileRows([j({ job_id: "p", status: "pending", title: "b.txt", source_id: null })], []);
    expect(rows[0]).toMatchObject({ key: "p", title: "b.txt", status: "queued" });
  });

  it("orders action-needed first, saved last", () => {
    const rows = buildFileRows([
      j({ job_id: "s", kind: "analyze", status: "done", source_id: "S1", title: "saved.pdf", result: committedResult }),
      j({ job_id: "e", kind: "analyze", status: "error", source_id: "S2", title: "err.pdf", error_detail: "x", is_retryable: true }),
    ], [{ source_id: "S3", title: "rev.txt", created_at: "" } as AwaitingReview]);
    expect(rows.map((r) => r.status)).toEqual(["awaiting_review", "error", "saved"]);
  });

  it("an analyzing row carries its analyze job (so the panel can render stage progress)", () => {
    const analyze = j({ job_id: "a", kind: "analyze", status: "running", source_id: "S",
      title: "deck.pptx", stage: "extract", step_i: 2, step_n: 5 });
    const rows = buildFileRows([analyze], []);
    expect(rows[0]).toMatchObject({ status: "analyzing", title: "deck.pptx" });
    expect(rows[0].analyzeJob).toBe(analyze);
  });
});
