import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "motion/react";
import { MaintenancePanel, HISTORY_INTEGRITY_COPY } from "./MaintenancePanel";
import type {
  Brain, BrainHealthStats, CurateActivity, HistoryIntegrity, MaintenanceFinding, MaintenanceJobRow,
} from "../../api/types";
import * as client from "../../api/client";
import * as authApi from "../../api/auth";
import { TooltipProvider } from "@/components/ui/tooltip";
import { __resetToasts, __getToasts } from "@/components/ui/toast";

const BRAIN: Brain = { id: "b1", name: "Research", description: "papers" };

// A representative brain composition so the header can read "117 entities · 200 facts · 43 pages" and
// frame the hollow-entity count against a positive denominator.
const STATS: BrainHealthStats = { entities: 117, facts: 200, pages: 43, sources: 12 };
const lintResult = (findings: MaintenanceFinding[], stats: BrainHealthStats | null = STATS) =>
  ({ kind: "lint" as const, findings, stats });

// Build N empty-entity (report-only) findings — the ServiceNow-shaped hollow-name noise.
const emptyEntities = (n: number) =>
  Array.from({ length: n }, (_, i): MaintenanceFinding => ({
    kind: "empty_entity", target_id: `e${i}`, subject: `hollow-${i}`, detail: `hollow-${i} has no claims`,
  }));

// The panel is ALWAYS rendered under the app's global TooltipProvider in production (main.tsx), so the
// harness mirrors that (delay 0 so a hover opens synchronously in tests).
function wrap(brain: Brain = BRAIN, qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })) {
  const view = render(
    <TooltipProvider delayDuration={0}>
      <QueryClientProvider client={qc}>
        <MaintenancePanel brain={brain} />
      </QueryClientProvider>
    </TooltipProvider>,
  );
  const rerenderWith = (next: Brain) =>
    view.rerender(
      <TooltipProvider delayDuration={0}>
        <QueryClientProvider client={qc}>
          <MaintenancePanel brain={next} />
        </QueryClientProvider>
      </TooltipProvider>,
    );
  return { ...view, qc, rerenderWith };
}

// Findings across every kind — three actionable (duplicate → merge, contradiction → supersede,
// orphan → delete) plus report-only stats, WITH the preview fields so the panel can render
// plain-language before→after.
const FINDINGS: MaintenanceFinding[] = [
  { kind: "duplicate_node", target_id: "n1", related_id: "n0", subject: "Bedrock", related_label: "AWS Bedrock",
    detail: "'Bedrock' may duplicate 'AWS Bedrock' (vector-similar)" },
  { kind: "contradiction", target_id: "c1", related_id: "c0", subject: "launched 2026", related_label: "launched 2025",
    detail: "'launched 2026' contradicts still-active 'launched 2025'" },
  { kind: "orphan_page", target_id: "p1", subject: "entities/ghost.md",
    detail: "entities/ghost.md has no inbound or outbound links" },
  { kind: "stale_claim", target_id: "s1", subject: "joined 2019",
    detail: "claim aged > 365d without refresh: 'joined 2019'" },
];

beforeEach(() => {
  vi.restoreAllMocks();
  __resetToasts();
  // Auth OFF by default (single-operator). History + curation activity are fetched but empty unless a
  // test stubs them.
  vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: false, mode: "none" } as never);
  vi.spyOn(client, "getMaintenanceHistory").mockResolvedValue([]);
  vi.spyOn(client, "getCurationActivity").mockResolvedValue([]);
  // The tamper-evident seal check — default to a verified, empty brain so the ambient signal
  // resolves cleanly; the integrity-specific tests override this.
  vi.spyOn(client, "getHistoryIntegrity").mockResolvedValue(
    { ok: true, verified_count: 0, legacy_count: 0, total: 0, broken_seq: null, reason: "" },
  );
});

const clickCheck = () => userEvent.click(screen.getByRole("button", { name: /check .*health/i }));

// Approve one actionable finding by its checkbox, then walk through the confirm step to apply.
async function approveAndApply(name: RegExp) {
  await userEvent.click(screen.getByRole("checkbox", { name }));
  await userEvent.click(screen.getByRole("button", { name: /review .*apply/i }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(within(dialog).getByRole("button", { name: /apply|confirm/i }));
}

// ─────────────────────────────────────────────────────────────────────────────────────────────
// The lifecycle-aware read: an at-a-glance status word (never a grade), tiered sections, calm stats.
describe("MaintenancePanel — the informative check-up read", () => {
  it("messy brain: 'worth a look' status + tiered sections; 35 hollow entities are ONE collapsed stat row", async () => {
    const findings: MaintenanceFinding[] = [
      { kind: "contradiction", target_id: "c1", subject: "launched 2026", related_label: "launched 2025", detail: "x" },
      { kind: "duplicate_node", target_id: "n1", subject: "Bedrock", related_label: "AWS Bedrock", detail: "x" },
      { kind: "duplicate_node", target_id: "n2", subject: "RAG", related_label: "retrieval", detail: "x" },
      ...emptyEntities(35),
      ...Array.from({ length: 12 }, (_, i): MaintenanceFinding => ({ kind: "orphan_page", target_id: `p${i}`, subject: `pages/loose-${i}.md`, detail: "x" })),
      ...Array.from({ length: 3 }, (_, i): MaintenanceFinding => ({ kind: "stale_claim", target_id: `s${i}`, subject: `old-${i}`, detail: "x" })),
    ];
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(findings));
    wrap();
    await clickCheck();

    // Header: a calm status word (there ARE actionable items) + a Review CTA counting only them
    // (1 contradiction + 2 duplicates = 3), NEVER the scary 53.
    expect(await screen.findByText(/a couple of things worth a look/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /review 3\b/i })).toBeInTheDocument();
    expect(screen.getByText(/117 entities · 200 facts · 43 pages/)).toBeInTheDocument();

    // Worth-knowing volume is compressed to stat rows, not walls.
    expect(screen.getByText(/35 of 117 entities are still just names/i)).toBeInTheDocument();
    expect(screen.getByText(/12 pages aren't linked to anything/i)).toBeInTheDocument();
    expect(screen.getByText(/3 facts are aging or were replaced/i)).toBeInTheDocument();

    // CONSISTENT default-collapse: EVERY worth-knowing group starts as one calm row + "Show all N"
    // (none is special-cased open) — no items rendered, no pre-expanded "Hide" toggle anywhere.
    expect(screen.getByRole("button", { name: /show all 35/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /show all 12/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^show all 3$/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^hide$/i })).not.toBeInTheDocument();

    // The 35 hollow entities are NOT rendered as cards until the user asks — no wall.
    expect(screen.queryByText(/hollow-0\b/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /show all 35/i }));
    expect(await screen.findByText(/hollow-0\b/)).toBeInTheDocument();

    // Report-only kinds NEVER get an approve control — only the 3 actionable proposals do
    // (empty_entity is expanded now and still has zero checkboxes).
    expect(screen.getAllByRole("checkbox")).toHaveLength(3);

    // No machine jargon leaks.
    expect(screen.queryByText(/vector-similar/i)).not.toBeInTheDocument();
  });

  it("healthy brain: an earned all-clear ('Looking healthy'), never a grade", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    wrap();
    await clickCheck();
    expect(await screen.findByText(/looking healthy/i)).toBeInTheDocument();
    expect(screen.getByText(/nothing needs your attention/i)).toBeInTheDocument();
    // Composition still reads as a calm, positive stat (in the header + echoed in the all-clear card).
    expect(screen.getAllByText(/117 entities · 200 facts · 43 pages/).length).toBeGreaterThan(0);
    // No numeric health grade.
    expect(screen.queryByText(/\b\d{1,3}\s*%/)).not.toBeInTheDocument();
  });

  it("empty brain (all stats zero): a warm teaching state, not a scan wall or a scary score", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([], { entities: 0, facts: 0, pages: 0, sources: 0 }));
    wrap();
    await clickCheck();
    expect(await screen.findByText(/exactly where every brain starts/i)).toBeInTheDocument();
    // No status word / all-clear framing on an empty brain (there's nothing to grade).
    expect(screen.queryByText(/looking healthy/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/nothing needs your attention/i)).not.toBeInTheDocument();
  });

  it("header shows a plain trend from the previous run's finding count", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([
      { kind: "contradiction", target_id: "c1", subject: "a", related_label: "b", detail: "x" },
    ]));
    vi.spyOn(client, "getMaintenanceHistory").mockResolvedValue([
      { id: "j0", kind: "lint", mode: "interactive", status: "done", applied_changes: {}, created_at: "2026-08-10T10:00:00Z", findings_count: 28 },
    ]);
    wrap();
    await clickCheck();
    expect(await screen.findByText(/down from 28/i)).toBeInTheDocument();
  });
});

// ─────────────────────────────────────────────────────────────────────────────────────────────
// The actionable flow is unchanged in substance: nothing pre-checked, explicit confirm, honest
// reversibility, report-only kinds never mutate.
describe("MaintenancePanel — actionable flow (approve → confirm → apply)", () => {
  it("a duplicate shows a plain-English before→after (survivor name), no raw jargon", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);

    expect(screen.getByText(/merge .*bedrock.* into .*AWS Bedrock/i)).toBeInTheDocument();
    expect(screen.queryByText(/vector-similar/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/> 365d/i)).not.toBeInTheDocument();
  });

  it("Apply requires the confirm step — approving does NOT immediately prune", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    const prune = vi.spyOn(client, "runPrune").mockResolvedValue({ kind: "prune", findings: [], applied: 1, skipped: 0, outcomes: [] });
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);

    await userEvent.click(screen.getByRole("checkbox", { name: /merge.*bedrock/i }));
    await userEvent.click(screen.getByRole("button", { name: /review .*apply/i }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(prune).not.toHaveBeenCalled();
  });

  it("confirm dialog is honest: a merge is permanent (can't be undone)", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    vi.spyOn(client, "runPrune").mockResolvedValue({ kind: "prune", findings: [], applied: 1, skipped: 0, outcomes: [] });
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);
    await userEvent.click(screen.getByRole("checkbox", { name: /merge.*bedrock/i }));
    await userEvent.click(screen.getByRole("button", { name: /review .*apply/i }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/can.?t be undone/i)).toBeInTheDocument();
  });

  it("confirm dialog is honest: superseding a fact is reversible", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    vi.spyOn(client, "runPrune").mockResolvedValue({ kind: "prune", findings: [], applied: 1, skipped: 0, outcomes: [] });
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);
    await userEvent.click(screen.getByRole("checkbox", { name: /supersede|retire/i }));
    await userEvent.click(screen.getByRole("button", { name: /review .*apply/i }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/reversible/i)).toBeInTheDocument();
    expect(within(dialog).queryByText(/can.?t be undone/i)).not.toBeInTheDocument();
  });

  it("approving ONE + confirming → runPrune with exactly that {kind,target_id}", async () => {
    vi.spyOn(client, "runPrune").mockResolvedValue({ kind: "prune", findings: [], applied: 1, skipped: 0,
      outcomes: [{ kind: "duplicate_node", target_id: "n1", applied: true, reason: "applied", subject: "Bedrock" }] });
    const lint = vi.spyOn(client, "runLint")
      .mockResolvedValueOnce(lintResult(FINDINGS))
      .mockResolvedValueOnce(lintResult([]));
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);

    await approveAndApply(/merge.*bedrock/i);
    await waitFor(() => expect(client.runPrune).toHaveBeenCalledTimes(1));
    expect(client.runPrune).toHaveBeenCalledWith("b1", [{ kind: "duplicate_node", target_id: "n1" }]);
    await waitFor(() => expect(lint).toHaveBeenCalledTimes(2));
  });

  it("ApplyBar denominator is COHERENT with the header — the worth-acting-on set, not hidden orphans", async () => {
    // FINDINGS = 1 duplicate (worth_a_look) + 1 contradiction (worth_deciding) + 1 orphan_page + 1
    // stale_claim (both worth_knowing). attentionCount = 2; the orphan lives hidden in a collapsed
    // row and must NOT inflate the "N suggested changes" denominator (it used to read "of 3").
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);
    // Header counts only the two worth-acting-on items.
    expect(screen.getByRole("button", { name: /review 2\b/i })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("checkbox", { name: /merge.*bedrock/i }));
    // The bar's denominator matches the header ("of 2"), NEVER the old orphan-inflated "of 3".
    expect(await screen.findByText(/of 2 suggested changes/i)).toBeInTheDocument();
    expect(screen.queryByText(/of 3 suggested/i)).not.toBeInTheDocument();
  });

  it("Select all / Deselect all toggles every review item at once", async () => {
    // FINDINGS has 2 primary review items (1 duplicate + 1 contradiction); the orphan/stale are NOT
    // counted (report-only / de-emphasized), so the bulk toggle governs exactly the 2.
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);

    // Nothing selected yet → "Select all 2"; the review checkboxes start unchecked.
    const checkboxes = screen.getAllByRole("checkbox");
    expect(checkboxes).toHaveLength(2);
    checkboxes.forEach((cb) => expect(cb).not.toBeChecked());
    await userEvent.click(await screen.findByRole("button", { name: /select all 2/i }));

    // One click checks BOTH; the bar reads "2 of 2" and the toggle flips to "Deselect all".
    screen.getAllByRole("checkbox").forEach((cb) => expect(cb).toBeChecked());
    expect(screen.getByText(/of 2 suggested changes/i)).toBeInTheDocument();
    const deselect = screen.getByRole("button", { name: /deselect all/i });

    // Deselect all clears them and the bar returns to the empty prompt.
    await userEvent.click(deselect);
    screen.getAllByRole("checkbox").forEach((cb) => expect(cb).not.toBeChecked());
    expect(screen.getByText(/nothing chosen yet/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /select all 2/i })).toBeInTheDocument();
  });

  it("report-only findings are never sent in a prune payload", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    const prune = vi.spyOn(client, "runPrune").mockResolvedValue({ kind: "prune", findings: [], applied: 2, skipped: 0, outcomes: [] });
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);

    // Approve every actionable proposal card (the 2 attention-tier checkboxes), then confirm.
    for (const box of screen.getAllByRole("checkbox")) await userEvent.click(box);
    await userEvent.click(screen.getByRole("button", { name: /review .*apply/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: /apply|confirm/i }));

    await waitFor(() => expect(prune).toHaveBeenCalledTimes(1));
    const sent = prune.mock.calls[0][1].map((f) => f.kind).sort();
    expect(sent).not.toContain("stale_claim");
    expect(sent).not.toContain("empty_entity");
    expect(sent).toEqual(["contradiction", "duplicate_node"]);
  });

  it("two same-kind proposals get DISTINCT accessible names on their approve controls", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([
      { kind: "duplicate_node", target_id: "n1", subject: "Bedrock", related_label: "AWS Bedrock", detail: "x" },
      { kind: "duplicate_node", target_id: "n2", subject: "RAG", related_label: "retrieval pipeline", detail: "x" },
    ]));
    wrap();
    await clickCheck();
    await screen.findByRole("heading", { name: /possible duplicate entities/i });

    const boxes = screen.getAllByRole("checkbox");
    expect(boxes).toHaveLength(2);
    expect(screen.getByRole("checkbox", { name: /bedrock/i })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /RAG/i })).toBeInTheDocument();
    const [a, b] = boxes.map((el) => el.getAttribute("aria-labelledby"));
    expect(a).not.toEqual(b);
  });

  it("result: per-item outcomes + a completion toast + re-scan → the earned all-clear", async () => {
    const lint = vi.spyOn(client, "runLint")
      .mockResolvedValueOnce(lintResult(FINDINGS))
      .mockResolvedValueOnce(lintResult([]));
    vi.spyOn(client, "runPrune").mockResolvedValue({
      kind: "prune", findings: [], applied: 1, skipped: 1,
      outcomes: [
        { kind: "duplicate_node", target_id: "n1", applied: true, reason: "applied", subject: "Bedrock" },
        { kind: "contradiction", target_id: "c1", applied: false, reason: "no change needed", subject: "launched 2026" },
      ],
    });
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);
    await approveAndApply(/merge.*bedrock/i);

    expect(await screen.findByText(/applied 1, skipped 1/i)).toBeInTheDocument();
    expect(screen.getByText(/no change needed/i)).toBeInTheDocument();
    await waitFor(() => expect(__getToasts().length).toBeGreaterThan(0));
    await waitFor(() => expect(lint).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/nothing needs your attention/i)).toBeInTheDocument();
  });

  it("unlinked pages: Delete is de-emphasized but still routes through the approve → confirm flow", async () => {
    vi.spyOn(client, "runLint")
      .mockResolvedValueOnce(lintResult([{ kind: "orphan_page", target_id: "p1", subject: "pages/ghost.md", detail: "x" }]))
      .mockResolvedValueOnce(lintResult([]));
    const prune = vi.spyOn(client, "runPrune").mockResolvedValue({
      kind: "prune", findings: [], applied: 1, skipped: 0,
      outcomes: [{ kind: "orphan_page", target_id: "p1", applied: true, reason: "applied", subject: "pages/ghost.md" }],
    });
    wrap();
    await clickCheck();
    // The orphan is a calm "worth knowing" stat, NOT a delete card up front.
    expect(await screen.findByText(/1 page isn't linked to anything/i)).toBeInTheDocument();
    // No checkbox up front (delete is never pushed).
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);

    await userEvent.click(screen.getByRole("button", { name: /show all 1/i }));
    await userEvent.click(await screen.findByRole("button", { name: /^delete$/i }));
    // Choosing delete reveals the apply bar → confirm, honest that it's permanent.
    await userEvent.click(screen.getByRole("button", { name: /review .*apply/i }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/can.?t be undone/i)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: /apply|confirm/i }));

    await waitFor(() => expect(prune).toHaveBeenCalledWith("b1", [{ kind: "orphan_page", target_id: "p1" }]));
  });
});

// ─────────────────────────────────────────────────────────────────────────────────────────────
describe("MaintenancePanel — session dismiss ('ignore for now')", () => {
  it("ignore-for-now removes a row and decrements the header Review count", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([
      { kind: "duplicate_node", target_id: "n1", subject: "Bedrock", related_label: "AWS Bedrock", detail: "x" },
      { kind: "duplicate_node", target_id: "n2", subject: "RAG", related_label: "retrieval", detail: "x" },
    ]));
    wrap();
    await clickCheck();
    expect(await screen.findByRole("button", { name: /review 2\b/i })).toBeInTheDocument();

    await userEvent.click(screen.getAllByRole("button", { name: /ignore for now/i })[0]);
    expect(await screen.findByRole("button", { name: /review 1\b/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /review 2\b/i })).not.toBeInTheDocument();
  });

  it("'ignore all for now' clears a whole worth-knowing group", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([
      ...Array.from({ length: 3 }, (_, i): MaintenanceFinding => ({ kind: "stale_claim", target_id: `s${i}`, subject: `old-${i}`, detail: "x" })),
    ]));
    wrap();
    await clickCheck();
    expect(await screen.findByText(/3 facts are aging or were replaced/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /show all 3/i }));
    await userEvent.click(await screen.findByRole("button", { name: /ignore all for now/i }));
    await waitFor(() => expect(screen.queryByText(/3 facts are aging/i)).not.toBeInTheDocument());
    // With nothing left, the earned all-clear shows.
    expect(await screen.findByText(/nothing needs your attention/i)).toBeInTheDocument();
  });
});

// ─────────────────────────────────────────────────────────────────────────────────────────────
describe("MaintenancePanel — progressive disclosure", () => {
  it("a big actionable group peeks the first 3 behind a TWO-WAY 'Show all N' toggle (aria-expanded)", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(
      Array.from({ length: 6 }, (_, i): MaintenanceFinding => ({ kind: "duplicate_node", target_id: `n${i}`, subject: `dup-${i}`, related_label: `keep-${i}`, detail: "x" })),
    ));
    wrap();
    await clickCheck();
    await screen.findByRole("heading", { name: /possible duplicate entities/i });

    expect(screen.getAllByRole("checkbox")).toHaveLength(3);
    const toggle = screen.getByRole("button", { name: /show all 6/i });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);
    expect(screen.getAllByRole("checkbox")).toHaveLength(6);

    // Two-way (unlike the old one-way expand): the same control re-collapses, matching the
    // worth-knowing rows, with aria-expanded reflecting state throughout.
    const hide = screen.getByRole("button", { name: /^hide$/i });
    expect(hide).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(hide);
    await waitFor(() => expect(screen.getAllByRole("checkbox")).toHaveLength(3));
    expect(screen.getByRole("button", { name: /show all 6/i })).toHaveAttribute("aria-expanded", "false");
  });
});

// ─────────────────────────────────────────────────────────────────────────────────────────────
describe("MaintenancePanel — error handling + recent activity", () => {
  it("recent runs: history is fetched and surfaced without a fresh scan", async () => {
    const history: MaintenanceJobRow[] = [
      { id: "j1", kind: "prune", mode: "interactive", status: "done", applied_changes: { applied: 2, skipped: 1 }, created_at: "2026-07-25T10:00:00Z", findings_count: 3 },
      { id: "j2", kind: "lint", mode: "auto", status: "done", applied_changes: {}, created_at: "2026-07-24T10:00:00Z", findings_count: 5 },
    ];
    vi.spyOn(client, "getMaintenanceHistory").mockResolvedValue(history);
    wrap();
    expect(await screen.findByText(/recent activity/i)).toBeInTheDocument();
  });

  it("403 from lint → graceful 'managed by the owner' note, not an error", async () => {
    vi.spyOn(client, "runLint").mockRejectedValue(new Error("API 403: forbidden"));
    wrap();
    await clickCheck();
    expect(await screen.findByText(/managed by the brain.?s owner/i)).toBeInTheDocument();
    expect(screen.queryByText(/couldn.?t/i)).not.toBeInTheDocument();
  });

  it("403 from prune → graceful 'managed by the owner' note", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    vi.spyOn(client, "runPrune").mockRejectedValue(new Error("API 403: forbidden"));
    wrap();
    await clickCheck();
    await screen.findByText(/a couple of things worth a look/i);
    await approveAndApply(/merge.*bedrock/i);
    expect(await screen.findByText(/managed by the brain.?s owner/i)).toBeInTheDocument();
  });

  it("a non-403 failure (500) shows 'Couldn't run maintenance', NOT the owner note", async () => {
    vi.spyOn(client, "runLint").mockRejectedValue(new Error("API 500: upstream returned 403"));
    wrap();
    await clickCheck();
    expect(await screen.findByText(/couldn.?t run maintenance/i)).toBeInTheDocument();
    expect(screen.queryByText(/managed by the brain.?s owner/i)).not.toBeInTheDocument();
  });

  it("reduced-motion: the full flow renders + works under MotionConfig reducedMotion='always'", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(FINDINGS));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    render(
      <MotionConfig reducedMotion="always">
        <TooltipProvider delayDuration={0}>
          <QueryClientProvider client={qc}>
            <MaintenancePanel brain={BRAIN} />
          </QueryClientProvider>
        </TooltipProvider>
      </MotionConfig>,
    );
    await clickCheck();
    expect(await screen.findByText(/a couple of things worth a look/i)).toBeInTheDocument();
    // The approve controls are present + operable with motion off (2 actionable proposals).
    expect(screen.getAllByRole("checkbox")).toHaveLength(2);
    await userEvent.click(screen.getByRole("checkbox", { name: /merge.*bedrock/i }));
    expect(screen.getByRole("button", { name: /review .*apply/i })).toBeEnabled();
  });
});

// The OPTIONAL vocabulary-consolidation surface (worth_a_look for a type merge; worth_knowing for
// a relation look-alike). A type merge inherits the batched, owner-gated, nothing-pre-checked approve
// UX and is labelled REVERSIBLE; a relation look-alike is a calm report-only stat. Never leaks the raw
// enum.
describe("MaintenancePanel — vocabulary consolidation (F3)", () => {
  const TYPE_FINDINGS: MaintenanceFinding[] = [
    { kind: "duplicate_type", target_id: "t1", related_id: "t0", subject: "Company", related_label: "Organization",
      detail: "'Company' looks like 'Organization' (85% similar)" },
    { kind: "duplicate_relation", target_id: "r1", related_id: "r0", subject: "employed_by", related_label: "works_at",
      detail: "'employed_by' looks like 'works_at' (88% similar)" },
  ];

  it("renders a duplicate_type as a plain-English, REVERSIBLE merge proposal (no raw enum leaks)", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(TYPE_FINDINGS));
    wrap();
    await clickCheck();

    expect(await screen.findByRole("heading", { name: /look-alike types/i })).toBeInTheDocument();
    expect(screen.getByText(/merge .*company.* into .*organization/i)).toBeInTheDocument();
    expect(screen.getByText(/reversible/i)).toBeInTheDocument();
    expect(screen.queryByText(/duplicate_type/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/duplicate_relation/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/% similar/i)).not.toBeInTheDocument();
  });

  it("a duplicate_relation is a calm report-only stat — no approve control", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult(TYPE_FINDINGS));
    wrap();
    await clickCheck();
    // Exactly ONE approve control (the type merge); the relation look-alike is a worth-knowing stat.
    expect(await screen.findByRole("heading", { name: /look-alike types/i })).toBeInTheDocument();
    expect(screen.getByText(/1 connection looks like another/i)).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
    expect(screen.queryByRole("checkbox", { name: /employed_by/i })).not.toBeInTheDocument();
  });

  it("approving a duplicate_type + confirming → runPrune with exactly that {kind,target_id}", async () => {
    vi.spyOn(client, "runLint")
      .mockResolvedValueOnce(lintResult(TYPE_FINDINGS))
      .mockResolvedValueOnce(lintResult([]));
    const prune = vi.spyOn(client, "runPrune").mockResolvedValue({
      kind: "prune", findings: [], applied: 1, skipped: 0,
      outcomes: [{ kind: "duplicate_type", target_id: "t1", applied: true, reason: "applied", subject: "Company" }],
    });
    wrap();
    await clickCheck();
    await screen.findByRole("heading", { name: /look-alike types/i });

    await userEvent.click(screen.getByRole("checkbox"));
    await userEvent.click(screen.getByRole("button", { name: /review .*apply/i }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/reversible/i)).toBeInTheDocument();
    expect(within(dialog).queryByText(/can.?t be undone/i)).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: /apply|confirm/i }));

    await waitFor(() => expect(prune).toHaveBeenCalledTimes(1));
    expect(prune).toHaveBeenCalledWith("b1", [{ kind: "duplicate_type", target_id: "t1" }]);
  });
});

describe("MaintenancePanel — curation sharing toggle (owner opt-in)", () => {
  it("hidden when the brain is shared-with-me (a known non-owner)", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc" } as never);
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    wrap({ ...BRAIN, shared: true, shared_by: { id: "o1", name: "Ada" } });
    await waitFor(() => expect(screen.getByRole("button", { name: /check .*health/i })).toBeInTheDocument());
    expect(screen.queryByRole("switch", { name: /collaborators/i })).not.toBeInTheDocument();
  });

  it("shown (owner-ish, auth on) and calls setCurationShared", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc" } as never);
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    const set = vi.spyOn(client, "setCurationShared").mockResolvedValue({ curation_shared: true });
    wrap({ ...BRAIN, curation_shared: false });
    const toggle = await screen.findByRole("switch", { name: /collaborators/i });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    await userEvent.click(toggle);
    await waitFor(() => expect(set).toHaveBeenCalledWith("b1", true));
  });

  it("reflects the SERVER value from the brain prop + invalidates on success (no desync)", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc" } as never);
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    const set = vi.spyOn(client, "setCurationShared").mockResolvedValue({ curation_shared: true });
    const { qc, rerenderWith } = wrap({ ...BRAIN, curation_shared: false });
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const toggle = await screen.findByRole("switch", { name: /collaborators/i });
    await userEvent.click(toggle);
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ["brain", "b1"] }));
    rerenderWith({ ...BRAIN, curation_shared: true });
    await waitFor(() => expect(screen.getByRole("switch", { name: /collaborators/i })).toHaveAttribute("aria-checked", "true"));
    rerenderWith({ ...BRAIN, curation_shared: false });
    await waitFor(() => expect(screen.getByRole("switch", { name: /collaborators/i })).toHaveAttribute("aria-checked", "false"));
    expect(set).toHaveBeenCalledTimes(1);
  });

  it("toggle failure surfaces a retry hint (and does not crash)", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc" } as never);
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "setCurationShared").mockRejectedValue(new Error("API 403: forbidden"));
    wrap({ ...BRAIN, curation_shared: false });
    const toggle = await screen.findByRole("switch", { name: /collaborators/i });
    await userEvent.click(toggle);
    expect(await screen.findByText(/couldn.?t update/i)).toBeInTheDocument();
    expect(toggle).toHaveAttribute("aria-checked", "false");
  });
});

// The curate-activity feed makes the knowledge-decision attribution (who / when / why of every
// supersede, merge, delete) VISIBLE in the Health tab. Owner/curation-gated server-side; the panel
// fetches it via react-query (like the maintenance history) and hides it on empty/forbidden/failed.
describe("MaintenancePanel — curation activity feed", () => {
  const CURATE: CurateActivity[] = [
    { actor: { id: "u1", name: "Ada Lovelace" }, summary: 'Merged duplicate "acme" into "Acme"', at: "2026-08-02T10:00:00Z" },
    { actor: null, summary: 'Deleted orphan page "entities/ghost.md"', at: "2026-08-01T10:00:00Z" },
  ];

  it("surfaces each curate decision with its actor name + the human summary", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc" } as never);
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getCurationActivity").mockResolvedValue(CURATE);
    wrap();
    expect(await screen.findByRole("heading", { name: /curation activity/i })).toBeInTheDocument();
    expect(screen.getByText(/merged duplicate .*acme.* into .*acme/i)).toBeInTheDocument();
    expect(screen.getByText("Ada Lovelace")).toBeInTheDocument();
    expect(screen.getByText(/deleted orphan page/i)).toBeInTheDocument();
    expect(screen.getByText(/unattributed/i)).toBeInTheDocument();
  });

  it("none-mode: a NULL actor renders as 'you' (single-operator, byte-identical)", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getCurationActivity").mockResolvedValue([
      { actor: null, summary: 'Superseded claim "old" with "new"', at: "2026-08-01T10:00:00Z" },
    ]);
    wrap();
    expect(await screen.findByRole("heading", { name: /curation activity/i })).toBeInTheDocument();
    expect(screen.getByText(/superseded claim/i)).toBeInTheDocument();
    expect(screen.getByText("you")).toBeInTheDocument();
    expect(screen.queryByText(/unattributed/i)).not.toBeInTheDocument();
  });

  it("hides the feed entirely when there are no curate decisions", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getCurationActivity").mockResolvedValue([]);
    wrap();
    await waitFor(() => expect(screen.getByRole("button", { name: /check .*health/i })).toBeInTheDocument());
    expect(screen.queryByRole("heading", { name: /curation activity/i })).not.toBeInTheDocument();
  });

  it("degrades quietly: a forbidden/failed feed hides the section, panel stays usable", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getCurationActivity").mockRejectedValue(new Error("API 403: forbidden"));
    wrap();
    await waitFor(() => expect(screen.getByRole("button", { name: /check .*health/i })).toBeInTheDocument());
    expect(screen.queryByRole("heading", { name: /curation activity/i })).not.toBeInTheDocument();
  });
});

// Tamper-evidence: the ambient "History verified ✓" seal. The panel fetches /history-integrity
// (owner/curation-gated like the curate feed). A verified chain reads quiet + positive; a broken chain
// reads as a CALM, honest warning (never a red error blowup); a 403 renders the same calm owner-note
// the rest of the tab uses. The hover tooltip explains the tamper-EVIDENT seal without overclaiming.
describe("MaintenancePanel — history integrity seal (B₁)", () => {
  const OK: HistoryIntegrity = { ok: true, verified_count: 4, legacy_count: 0, total: 4, broken_seq: null, reason: "" };

  it("verified: a quiet, positive 'History verified' signal (no alarm)", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getHistoryIntegrity").mockResolvedValue(OK);
    wrap();
    expect(await screen.findByText(/history verified/i)).toBeInTheDocument();
    expect(screen.queryByText(/doesn.?t match its seal/i)).not.toBeInTheDocument();
  });

  it("a brand-new brain (no sealed events) reads as verified, never an error", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getHistoryIntegrity").mockResolvedValue(
      { ok: true, verified_count: 0, legacy_count: 0, total: 0, broken_seq: null, reason: "" },
    );
    wrap();
    expect(await screen.findByText(/history verified/i)).toBeInTheDocument();
    expect(screen.queryByText(/couldn.?t/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/doesn.?t match its seal/i)).not.toBeInTheDocument();
  });

  it("broken: a CALM, honest warning + plain-English detail (raw enum never leaks)", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getHistoryIntegrity").mockResolvedValue(
      { ok: false, verified_count: 3, legacy_count: 0, total: 5, broken_seq: 4, reason: "entry_hash_mismatch" },
    );
    wrap();
    expect(await screen.findByText(/doesn.?t match its seal/i)).toBeInTheDocument();
    expect(screen.getByText(/edited/i)).toBeInTheDocument();
    expect(screen.queryByText(/entry_hash_mismatch/i)).not.toBeInTheDocument();
  });

  it("403 → a calm 'managed by the owner' note, never an error", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getHistoryIntegrity").mockRejectedValue(new Error("API 403: forbidden"));
    wrap();
    expect(await screen.findByText(/history verification is managed by the .*owner/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /check .*health/i })).toBeInTheDocument();
  });

  it("a non-403 failure degrades quietly — the signal simply hides", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getHistoryIntegrity").mockRejectedValue(new Error("API 500: boom"));
    wrap();
    await waitFor(() => expect(screen.getByRole("button", { name: /check .*health/i })).toBeInTheDocument());
    expect(screen.queryByText(/history verified/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/doesn.?t match its seal/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/managed by the .*owner/i)).not.toBeInTheDocument();
  });

  it("tooltip: plain-language HONEST copy on hover, and never overclaims 'tamper-proof'", async () => {
    vi.spyOn(client, "runLint").mockResolvedValue(lintResult([]));
    vi.spyOn(client, "getHistoryIntegrity").mockResolvedValue(OK);
    wrap();
    const trigger = await screen.findByRole("button", { name: /history verified/i });
    await userEvent.hover(trigger);
    expect((await screen.findAllByText(/nothing has been edited, deleted, or reordered/i)).length).toBeGreaterThan(0);
    expect(HISTORY_INTEGRITY_COPY).toMatch(/tamper-evident/i);
    expect(HISTORY_INTEGRITY_COPY.toLowerCase()).not.toContain("tamper-proof");
    expect(HISTORY_INTEGRITY_COPY.toLowerCase()).not.toContain("nothing changed after it was shared");
  });
});
