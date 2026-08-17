import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { BrainProvider, useBrainState } from "../state/BrainContext";
import { TooltipProvider } from "../components/ui/tooltip";
import { IngestView, CommittedSummary } from "./IngestView";
import * as client from "../api/client";
import type { AwaitingReview, IngestJob, IngestResult, StagedPlan } from "../api/types";

function renderWithProviders(ui: React.ReactNode) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <BrainProvider>
          {/* IngestView uses useNavigate (the saved-view "Ask about it" CTA) + useParams. */}
          <MemoryRouter>{ui}</MemoryRouter>
        </BrainProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
}

function SeedActive() {
  const { setActiveBrainId } = useBrainState();
  return <button onClick={() => setActiveBrainId("b1")}>seed</button>;
}

// Render, seed the active brain, queue one file in the upload list.
async function seedAndQueue(filename = "notes.txt") {
  renderWithProviders(<><SeedActive /><IngestView /></>);
  await userEvent.click(screen.getByText("seed"));
  const file = new File([new Blob(["Alice joined Acme in 2020."])], filename, { type: "text/plain" });
  await userEvent.upload(screen.getByLabelText(/file/i) as HTMLInputElement, file);
  return file;
}

function doneJob(kind: string, result: IngestResult): IngestJob {
  return {
    job_id: "j1", kind, status: "done", stage: "done", step_i: 0, step_n: 0,
    detail: "", source_id: result.source_id, result, error_detail: null,
    is_retryable: false, title: "",
  };
}

beforeEach(() => vi.restoreAllMocks());

describe("IngestView — upload queue", () => {
  it("queues a file and submits via ingestDocuments (review on by default)", async () => {
    const spy = vi.spyOn(client, "ingestDocuments").mockResolvedValue({ job_ids: ["j1"] });
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    const file = await seedAndQueue();
    await userEvent.click(screen.getByRole("button", { name: /^(analyze|ingest)/i }));
    expect(spy).toHaveBeenCalledWith("b1", [file], expect.objectContaining({ review: true }));
  });

  it("file is the only required input — no submit button until a file is queued", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    renderWithProviders(<><SeedActive /><IngestView /></>);
    await userEvent.click(screen.getByText("seed"));
    // Design-faithful: the Analyze/Ingest CTA appears only once files are queued (the toggles +
    // CTA live in the queued-files block), so an empty queue simply has no submit affordance.
    expect(screen.queryByRole("button", { name: /^(analyze|ingest)/i })).not.toBeInTheDocument();
    // Queue a file → the CTA appears, enabled.
    const file = new File([new Blob(["x"])], "n.txt", { type: "text/plain" });
    await userEvent.upload(screen.getByLabelText(/file/i) as HTMLInputElement, file);
    expect(await screen.findByRole("button", { name: /^(analyze|ingest)/i })).toBeEnabled();
  });

  it("shows a hint that descriptions are optional and auto-generated", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    await seedAndQueue();
    expect(screen.getByText(/stoa writes one for you/i)).toBeInTheDocument();
  });
});

describe("IngestView — form polish", () => {
  it("does not label Documents as Required", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    await seedAndQueue();
    expect(screen.queryByText(/required/i)).not.toBeInTheDocument();
  });

  it("shows the shared-context box only for a multi-file batch, not a single file", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    renderWithProviders(<><SeedActive /><IngestView /></>);
    await userEvent.click(screen.getByText("seed"));
    expect(screen.queryByText(/context for/i)).not.toBeInTheDocument();
    // one file → no separate shared-context box (the per-file description field covers it)
    const file = new File(["x"], "a.txt", { type: "text/plain" });
    await userEvent.upload(screen.getByLabelText(/file/i) as HTMLInputElement, file);
    expect(screen.queryByText(/context for/i)).not.toBeInTheDocument();
    // a second file → the shared box appears, labeled by count
    const f2 = new File(["y"], "b.txt", { type: "text/plain" });
    await userEvent.upload(screen.getByLabelText(/file/i) as HTMLInputElement, f2);
    expect(await screen.findByText(/context for all 2 files/i)).toBeInTheDocument();
  });

  it("shows a concise description hint (not the old paragraph)", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    await seedAndQueue();
    expect(screen.getByText(/stoa writes one/i)).toBeInTheDocument();
    expect(screen.queryByText(/guides extraction and retrieval/i)).not.toBeInTheDocument();
  });
});

describe("IngestView — human-review consent", () => {
  it("turning review off opens a consent dialog and does not flip until confirmed", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    await seedAndQueue();
    const sw = screen.getByRole("switch", { name: /review before saving/i });
    expect(sw).toBeChecked();
    await userEvent.click(sw);
    expect(await screen.findByText(/turn off human review/i)).toBeInTheDocument();
    expect(sw).toBeChecked(); // not flipped until confirmed
    await userEvent.click(screen.getByRole("button", { name: /keep review on/i }));
    expect(sw).toBeChecked();
  });

  it("confirming the dialog turns review off", async () => {
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([]);
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    await seedAndQueue();
    const sw = screen.getByRole("switch", { name: /review before saving/i });
    await userEvent.click(sw);
    await userEvent.click(await screen.findByRole("button", { name: /turn off review/i }));
    expect(sw).not.toBeChecked();
  });
});

// After analyze, a staged source shows as a Review row; clicking it opens the review panel.
// Shared by the description-editor test and the entity-resolution tests below.
async function reachReview(plan: StagedPlan, commitResult?: Partial<IngestResult>) {
  vi.spyOn(client, "ingestDocuments").mockResolvedValue({ job_ids: ["j1"] });
  vi.spyOn(client, "listIngestJobs").mockResolvedValue([
    doneJob("analyze", { source_id: "s1", committed: false, new_entities: 1, updated_entities: 0,
      new_claims: 0, contradictions: 0, pages_written: 0 }),
  ]);
  const awaiting: AwaitingReview[] = [{ source_id: "s1", title: "notes.txt", created_at: "" }];
  vi.spyOn(client, "listAwaitingReview").mockResolvedValue(awaiting);
  vi.spyOn(client, "getReview").mockResolvedValue(plan);
  const commitSpy = vi.spyOn(client, "commitSource").mockResolvedValue({ job_id: "j2" });
  vi.spyOn(client, "getIngestJob").mockResolvedValue({ ...doneJob("commit",
    { source_id: "s1", committed: true, new_entities: 1, updated_entities: 0, new_claims: 0,
      contradictions: 0, pages_written: 0, ...commitResult }), job_id: "j2" });
  await seedAndQueue();
  await userEvent.click(screen.getByRole("button", { name: /^(analyze|ingest)/i }));
  await userEvent.click(await screen.findByRole("button", { name: /^review$/i }));
  expect(await screen.findByText(/nothing saved yet/i)).toBeInTheDocument();
  return commitSpy;
}

const planWith = (over: Partial<StagedPlan> = {}): StagedPlan => ({
  source_id: "s1", description: "Auto description.", genre: "other", new_entities: 1, updated_entities: 0,
  total_claims: 0, contradictions: 0, merges_suggested: 0,
  groups: { person: [{ name: "Alice", type: "person", summary: "", is_new: true,
    claims: [], relationships: [], candidates: [], suggested: false }] },
  ...over,
});

describe("IngestView — review via activity panel", () => {
  it("shows the editable description and sends the edited value on approve", async () => {
    const commitSpy = await reachReview(planWith());
    const descInput = await screen.findByLabelText(/description/i) as HTMLInputElement;
    expect(descInput.value).toBe("Auto description.");
    await userEvent.clear(descInput);
    await userEvent.type(descInput, "My edit");
    await userEvent.click(screen.getByRole("button", { name: /save .* to your brain/i }));
    expect(commitSpy).toHaveBeenCalledWith("s1", expect.objectContaining({ description: "My edit" }));
  });

  it("review flow: clicking Review shows the grouped plan, then Approve commits", async () => {
    await reachReview(planWith({
      total_claims: 1,
      groups: { person: [{ name: "Alice", type: "person", summary: "Engineer", is_new: true,
        claims: ["Joined Acme in 2020"], relationships: ["works_at → Acme"], candidates: [],
        suggested: false }] },
    }));
    expect(await screen.findByText(/person \(1\)/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /save .* to your brain/i }));
    expect(await screen.findByText(/it's in your brain/i)).toBeInTheDocument();
  });

  it("invalidates the activity panel's job list after a commit completes (no stale Review row)", async () => {
    // Spy on the QueryClient all components share (created in renderWithProviders) so we can
    // assert the commit-completion path refreshes the panel's ["ingest-jobs"] query — without
    // which the stale "awaiting review" row lingers until the user navigates away.
    const invalidateSpy = vi.spyOn(QueryClient.prototype, "invalidateQueries");
    await reachReview(planWith());
    invalidateSpy.mockClear();  // ignore invalidations from the review-entry path
    await userEvent.click(screen.getByRole("button", { name: /save .* to your brain/i }));
    expect(await screen.findByText(/it's in your brain/i)).toBeInTheDocument();
    const keys = invalidateSpy.mock.calls.map((c) => JSON.stringify((c[0] as { queryKey: unknown })?.queryKey));
    expect(keys.some((k) => k?.includes("ingest-jobs"))).toBe(true);
  });
});

// The GBX org entity with a single 92% Globex candidate, pre-selected to merge.
const gbxEntity = {
  name: "GBX", type: "org", summary: "", is_new: true, claims: [], relationships: [],
  candidates: [{ node_id: "n-sn", name: "Globex", summary: "", confidence: 92 }],
  suggested: true,
};
const gbxPlan = (over: Partial<StagedPlan> = {}): StagedPlan =>
  planWith({ merges_suggested: 1, groups: { org: [gbxEntity] }, ...over });

describe("IngestView — entity resolution in review", () => {
  it("all-clear for brand-new entities says they are new to your brain (no slider)", async () => {
    await reachReview(planWith({
      groups: { org: [{ name: "Acme", type: "org", summary: "", is_new: true,
        claims: [], relationships: [], candidates: [], suggested: false }] },
    }));
    expect(await screen.findByText(/Resolve look-alikes/i)).toBeInTheDocument();
    expect(screen.getByText(/no look-alikes/i)).toBeInTheDocument();
    expect(screen.getByText(/new to your brain/i)).toBeInTheDocument();
    expect(screen.queryByText(/distinct/i)).not.toBeInTheDocument(); // misleading old copy is gone
    expect(screen.queryByRole("slider")).not.toBeInTheDocument();
  });

  it("all-clear for exact-match updates says entities were linked automatically", async () => {
    await reachReview(planWith({
      new_entities: 0, updated_entities: 1,
      groups: { org: [{ name: "Acme", type: "org", summary: "", is_new: false,
        claims: [], relationships: [], candidates: [], suggested: false }] },
    }));
    expect(await screen.findByText(/Resolve look-alikes/i)).toBeInTheDocument();
    expect(screen.getByText(/no look-alikes/i)).toBeInTheDocument();
    expect(screen.getByText(/linked|matched|automatically/i)).toBeInTheDocument();
    expect(screen.queryByText(/distinct/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("slider")).not.toBeInTheDocument();
  });

  it("renders a merge candidate with its confidence percent", async () => {
    await reachReview(gbxPlan());
    expect(await screen.findByText(/Resolve look-alikes/i)).toBeInTheDocument();
    expect(screen.getByText("92%")).toBeInTheDocument();
    // the candidate's name appears in the resolve control (alongside the example in the hint)
    expect(screen.getAllByText(/Globex/).length).toBeGreaterThanOrEqual(1);
  });

  it("names the extracted entity being resolved, not just the existing match", async () => {
    await reachReview(gbxPlan());
    await screen.findByText(/Resolve look-alikes/i);
    const resolve = within(document.getElementById("resolve-lookalikes")!);
    // the row reads "{extracted} · looks like {existing}" — both names present
    expect(resolve.getByText("GBX")).toBeInTheDocument();        // extracted entity
    expect(resolve.getByText("Globex")).toBeInTheDocument();  // existing match
    expect(resolve.getByText(/looks like/i)).toBeInTheDocument();
  });

  it("pre-selected merge is sent in the merges payload", async () => {
    const commitSpy = await reachReview(gbxPlan());
    expect(await screen.findByText(/Resolve look-alikes/i)).toBeInTheDocument();
    // suggested → pre-selected: approving sends the merge
    await userEvent.click(screen.getByRole("button", { name: /save .* to your brain/i }));
    expect(commitSpy).toHaveBeenCalledWith("s1", expect.objectContaining({
      merges: { GBX: "n-sn" },
    }));
  });

  it("toggling keep-separate removes the entity from the merges payload", async () => {
    const commitSpy = await reachReview(gbxPlan());
    expect(await screen.findByText(/Resolve look-alikes/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /keep separate/i }));
    await userEvent.click(screen.getByRole("button", { name: /save .* to your brain/i }));
    expect(commitSpy).toHaveBeenCalledWith("s1", expect.objectContaining({ merges: {} }));
  });

  it("review summary card shows the live counts, including merges suggested", async () => {
    await reachReview(gbxPlan());
    const summary = await screen.findByTestId("review-summary");
    expect(summary).toHaveTextContent(/Ready to save/i);
    expect(summary).toHaveTextContent(/1 entity/i);       // one entity in the plan
    expect(summary).toHaveTextContent(/1 merge suggested/i); // 92% ≥ 90% default → pre-merged
    expect(summary).toHaveTextContent(/0 claims/i);
  });

  it("a summary segment jumps to its section", async () => {
    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy; // jsdom doesn't implement it
    await reachReview(gbxPlan());
    // the resolve section the "merges suggested" segment points at must exist
    expect(document.getElementById("resolve-lookalikes")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /merge[s]? suggested/i }));
    expect(scrollSpy).toHaveBeenCalled();
  });

  it("moving the slider updates the live merge count in the summary", async () => {
    await reachReview(gbxPlan());
    const summary = await screen.findByTestId("review-summary");
    expect(summary).toHaveTextContent(/1 merge suggested/i);
    // raise the auto-merge threshold above the 92% candidate → it falls out of the merge set
    const slider = screen.getByRole("slider");
    slider.focus();
    await userEvent.keyboard("{ArrowRight}{ArrowRight}{ArrowRight}"); // 90 → 93
    expect(summary).toHaveTextContent(/0 merges suggested/i);
  });
});

// The old "shows the job error message when an analyze job fails" test no longer applies:
// analyze is no longer tracked as an activeJob, so IngestView doesn't surface analyze errors.
// Errored analyze jobs surface in the ActivityPanel with a Retry button — assert that path here.
describe("IngestView — errored analyze surfaces in the activity panel", () => {
  it("an errored, retryable analyze job shows a Retry control via the activity panel", async () => {
    vi.spyOn(client, "ingestDocuments").mockResolvedValue({ job_ids: ["j1"] });
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([]);
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([{
      job_id: "j1", kind: "analyze", status: "error", stage: "error", step_i: 0, step_n: 0,
      detail: "", source_id: null, result: null,
      error_detail: "Could not extract a knowledge graph from this document.",
      is_retryable: true, title: "notes.txt",
    }]);

    await seedAndQueue();
    await userEvent.click(screen.getByRole("button", { name: /^(analyze|ingest)/i }));

    expect(await screen.findByText(/could not extract a knowledge graph/i)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /retry/i })).toBeInTheDocument();
  });
});

describe("IngestView — discard confirmation", () => {
  it("discarding from the review panel asks for confirmation and only discards on confirm", async () => {
    const discardSpy = vi.spyOn(client, "discardSource").mockResolvedValue();
    await reachReview(planWith({ total_claims: 3,
      groups: { person: [{ name: "Alice", type: "person", summary: "", is_new: true,
        claims: ["a", "b", "c"], relationships: [], candidates: [], suggested: false }] } }));
    // first Discard (in the review panel) opens the dialog — nothing discarded yet
    await userEvent.click(screen.getByRole("button", { name: /^discard$/i }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/discard the analysis of/i)).toBeInTheDocument();
    expect(discardSpy).not.toHaveBeenCalled();
    // the dialog's own Discard confirms
    await userEvent.click(within(dialog).getByRole("button", { name: /^discard$/i }));
    expect(discardSpy).toHaveBeenCalledWith("s1");
  });
});


// The reload/login-safe scoped route: IngestView derives its brain URL-first, so
// /brains/:id/ingest works with NO active-brain state (survives reload/login/bookmark), while the
// top-level /ingest keeps the active-brain fallback (the picker prompt when none is set).
function wrapRouted(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <BrainProvider>
          <MemoryRouter initialEntries={[path]}>
            <Routes>
              <Route path="/brains/:id/ingest" element={<IngestView />} />
              <Route path="/ingest" element={<IngestView />} />
            </Routes>
          </MemoryRouter>
        </BrainProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

// The honesty payoff — the post-commit "It's in your brain." tally must not OVERCOUNT "new
// concepts". Part B may silently merge a plan-"new" node into one a sibling/concurrent writer made
// first; the digest keeps that node in new_entities but records it in merged_from_siblings, so the
// honest new count is (new_entities − merged_from_siblings) plus a "· N merged into existing" clause.
// When nothing merged, the line must read EXACTLY as before (no behavior change for the common case).
describe("CommittedSummary — honest post-commit tally", () => {
  // Collapse the rendered <p> to a single normalized string for exact-copy assertions.
  const line = (r: IngestResult) =>
    render(<CommittedSummary result={r} />).container.textContent!.replace(/\s+/g, " ").trim();
  const mk = (over: Partial<IngestResult> = {}): IngestResult => ({
    source_id: "s1", committed: true, new_entities: 5, updated_entities: 5, new_claims: 5,
    contradictions: 0, pages_written: 5, ...over });

  it("shows the TRUE-new count + a merged clause when merged_from_siblings > 0", () => {
    // 5 plan-"new", 2 silently merged → 3 truly new, 2 merged into existing.
    expect(line(mk({ new_entities: 5, merged_from_siblings: 2 })))
      .toBe("3 new concepts · 2 merged into existing · 5 updated · 5 claims · 5 pages");
  });

  it("reads EXACTLY as before (no merged clause) when merged_from_siblings === 0", () => {
    expect(line(mk({ new_entities: 3, merged_from_siblings: 0, updated_entities: 2, new_claims: 7, pages_written: 4 })))
      .toBe("3 new concepts · 2 updated · 7 claims · 4 pages");
  });

  it("treats a legacy payload with no merged_from_siblings field as zero merges", () => {
    const legacy = mk({ new_entities: 3, updated_entities: 2, new_claims: 7, pages_written: 4 });
    delete (legacy as Partial<IngestResult>).merged_from_siblings;
    expect(line(legacy)).toBe("3 new concepts · 2 updated · 7 claims · 4 pages");
  });

  it("clamps the true-new count at 0 (never negative) even if merged exceeds new", () => {
    expect(line(mk({ new_entities: 1, merged_from_siblings: 3, updated_entities: 0, new_claims: 0, pages_written: 0 })))
      .toBe("0 new concepts · 3 merged into existing · 0 updated · 0 claims · 0 pages");
  });

  it("pluralizes count nouns grammatically at n=1 (concept/claim/page singular; 0 stays plural)", () => {
    // 1 truly-new concept, 1 claim, 1 page → all singular; "updated" is a verb clause, unchanged.
    expect(line(mk({ new_entities: 1, updated_entities: 2, new_claims: 1, pages_written: 1 })))
      .toBe("1 new concept · 2 updated · 1 claim · 1 page");
    // 0 takes the plural in English.
    expect(line(mk({ new_entities: 0, updated_entities: 0, new_claims: 0, pages_written: 0 })))
      .toBe("0 new concepts · 0 updated · 0 claims · 0 pages");
  });
});

describe("IngestView — success view surfaces the merged clause end-to-end", () => {
  it("the post-commit view shows 'N merged into existing' when the commit merged siblings", async () => {
    await reachReview(planWith(), { new_entities: 3, merged_from_siblings: 2,
      updated_entities: 1, new_claims: 4, pages_written: 5 });
    await userEvent.click(screen.getByRole("button", { name: /save .* to your brain/i }));
    expect(await screen.findByText(/it's in your brain/i)).toBeInTheDocument();
    // true-new = 3 − 2 = 1 → singular "1 new concept" (not "concepts"), and the merged clause is present.
    expect(screen.getByText(/1 new concept\b/i)).toBeInTheDocument();
    expect(screen.getByText(/2 merged into existing/i)).toBeInTheDocument();
  });
});

describe("IngestView — brain scoping (URL-first)", () => {
  beforeEach(() => {
    // On mount ActivityPanel calls listAwaitingReview(brainId) + listIngestJobs(brainId); getReview/
    // useIngestJob are gated behind interaction and don't fire on a fresh render. Stub both to [].
    vi.spyOn(client, "listAwaitingReview").mockResolvedValue([] as never);
    vi.spyOn(client, "listIngestJobs").mockResolvedValue([] as never);
  });

  it("scoped route /brains/:id/ingest renders the upload UI from the URL brain, no active-brain state needed", async () => {
    // The reload/login-safety guarantee: NOTHING sets activeBrainId first, yet the upload UI renders
    // because the brain comes from the URL. This is what makes the magic link survive a login reload.
    wrapRouted("/brains/b1/ingest");
    expect(await screen.findByTestId("add-source-upload")).toBeVisible();
  });

  it("top-level /ingest with no active brain still shows the picker prompt", async () => {
    wrapRouted("/ingest");
    expect(await screen.findByText(/select a brain to ingest into/i)).toBeInTheDocument();
  });
});
