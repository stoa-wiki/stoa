import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, userEvent, waitFor, within } from "storybook/test";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@/components/ui/tooltip";
import { MaintenancePanel } from "./MaintenancePanel";
import type { Brain, BrainHealthStats, MaintenanceFinding } from "../../api/types";

/**
 * Views → Brain → MaintenancePanel — the per-brain **Health** tab, reworked into a calm, informative
 * "brain check-up". Not a problem console: the Open-World Assumption is the keystone — a
 * missing / hollow / unlinked thing is the NORMAL state as a brain grows, surfaced as a *stat worth
 * knowing*, never a defect. Reads top-down as a status word (never a grade) + composition stats,
 * then three feeling-based tiers (worth deciding → worth a look → worth knowing) with progressive
 * disclosure, a session-only "ignore for now", and lifecycle-aware states (empty / healthy / messy).
 *
 * Each story stubs `window.fetch` (via `parameters.api`) so the panel drives its REAL lint/prune/
 * history flow with no backend, then a `play` clicks "Check this brain's health" to surface the
 * state. Flip the Storybook theme toggle to review Paper (light) + dark; the a11y addon runs on each.
 */

// A representative brain composition so the header reads "117 entities · 200 facts · 43 pages".
const STATS: BrainHealthStats = { entities: 117, facts: 200, pages: 43, sources: 12 };

// The REAL ServiceNow-shaped mix the rework was measured against: mostly hollow-name noise + a few
// genuine orphans + aging facts, with a couple of duplicates and a single conflict buried in it.
const MESSY: MaintenanceFinding[] = [
  { kind: "contradiction", target_id: "c1", related_id: "c0", subject: "ServiceNow was founded in 2004", related_label: "ServiceNow was founded in 2003",
    detail: "conflicts" },
  { kind: "duplicate_node", target_id: "n1", related_id: "n0", subject: "ServiceNow", related_label: "Service-Now",
    detail: "vector-similar" },
  { kind: "duplicate_node", target_id: "n2", related_id: "n3", subject: "ITSM", related_label: "IT Service Management",
    detail: "vector-similar" },
  ...Array.from({ length: 35 }, (_, i): MaintenanceFinding => ({
    kind: "empty_entity", target_id: `e${i}`,
    subject: ["Andy Jassy", "Bill McDermott", "catalogs", "ai-search", "Fred Luddy", "Now Platform", "CMDB", "Kingston"][i % 8] + (i > 7 ? ` ${i}` : ""),
    detail: "no claims",
  })),
  ...Array.from({ length: 12 }, (_, i): MaintenanceFinding => ({
    kind: "orphan_page", target_id: `p${i}`, subject: `pages/release-notes-${i}.md`, detail: "no links",
  })),
  ...Array.from({ length: 3 }, (_, i): MaintenanceFinding => ({
    kind: "stale_claim", target_id: `s${i}`, subject: ["priced per-seat in 2019", "CEO as of 2019", "HQ in San Diego (2018)"][i], detail: "aged",
  })),
];

const ONE_CONFLICT: MaintenanceFinding[] = [
  { kind: "contradiction", target_id: "c1", related_id: "c0", subject: "the launch shipped in Q3", related_label: "the launch shipped in Q2",
    detail: "conflicts" },
];

// A minimal fetch stub keyed off the story's `parameters.api` — enough for the client's
// csrf-then-write path plus the auth-config the (owner-only) sharing toggle reads, the composition
// `stats` the lint now returns, the history read (+ `findings_count` trend), and the integrity seal.
type ApiParam = {
  auth_enabled?: boolean;
  lint?: MaintenanceFinding[];
  stats?: BrainHealthStats | null;
  status?: number;
  history?: unknown[];
  integrity?: unknown;
};
function installFetchStub(api: ApiParam) {
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  window.fetch = (async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.includes("/auth/csrf")) return json({ csrf: "" });
    if (url.includes("/auth/config")) return json({ auth_enabled: api.auth_enabled ?? false, mode: "none" });
    // The tamper-evident seal read — honors the 403 gate; otherwise the story's `integrity` or a
    // verified default (so the ambient "History verified ✓" signal renders faithfully).
    if (url.includes("/history-integrity")) {
      if (api.status && api.status !== 200) return json({ detail: "forbidden" }, api.status);
      return json(api.integrity ?? { ok: true, verified_count: 3, legacy_count: 0, total: 3, broken_seq: null, reason: "" });
    }
    if (url.includes("/maintenance/history")) {
      if (api.status && api.status !== 200) return json([], 200);
      return json(api.history ?? []);
    }
    if (url.includes("/maintenance")) {
      if (api.status && api.status !== 200) return json({ detail: "forbidden" }, api.status);
      return json({ kind: "lint", findings: api.lint ?? [], stats: api.stats === undefined ? STATS : api.stats });
    }
    if (url.includes("/curation-shared")) return json({ curation_shared: true });
    return json({});
  }) as typeof window.fetch;
}

const BRAIN: Brain = { id: "b1", name: "ServiceNow", description: "product knowledge" };

const meta = {
  title: "Views/Brain/MaintenancePanel",
  component: MaintenancePanel,
  parameters: { layout: "padded" },
  args: { brain: BRAIN },
  decorators: [
    (Story, ctx) => {
      installFetchStub((ctx.parameters.api ?? {}) as ApiParam);
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
      return (
        <TooltipProvider delayDuration={0}>
          <QueryClientProvider client={qc}>
            {/* Full-width wrapper (like the real BrainWorkspace mount) so the panel's OWN
                `mx-auto max-w-[720px]` centering is what governs — matching the sibling tabs and
                catching any regression to a full-window stretch. */}
            <div style={{ width: "100%" }}>
              <Story />
            </div>
          </QueryClientProvider>
        </TooltipProvider>
      );
    },
  ],
} satisfies Meta<typeof MaintenancePanel>;
export default meta;
type Story = StoryObj<typeof meta>;

// A brand-new, empty brain → a warm teaching state (no status, no scary zeros).
export const EmptyBrainNew: Story = {
  parameters: { api: { lint: [], stats: { entities: 0, facts: 0, pages: 0, sources: 0 } } satisfies ApiParam },
  play: async ({ canvasElement }) => {
    const c = within(canvasElement);
    await userEvent.click(c.getByRole("button", { name: /check .*health/i }));
    await waitFor(() => expect(c.getByText(/exactly where every brain starts/i)).toBeInTheDocument());
    // No status word / grade on an empty brain.
    expect(c.queryByText(/looking healthy/i)).not.toBeInTheDocument();
  },
};

// A growing, healthy brain → the earned all-clear ("Looking healthy") + a calm positive stat.
export const HealthyAllClear: Story = {
  parameters: {
    api: {
      lint: [], stats: STATS,
      history: [{ id: "j0", kind: "lint", mode: "auto", status: "done", applied_changes: {}, created_at: new Date(Date.now() - 8.6e7).toISOString(), findings_count: 4 }],
    } satisfies ApiParam,
  },
  play: async ({ canvasElement }) => {
    const c = within(canvasElement);
    await userEvent.click(c.getByRole("button", { name: /check .*health/i }));
    await waitFor(() => expect(c.getByText(/looking healthy/i)).toBeInTheDocument());
    expect(c.getByText(/nothing needs your attention/i)).toBeInTheDocument();
  },
};

// The REAL messy shape: ~35 hollow entities + 12 unlinked pages + 3 aging facts + 2 dups + 1 conflict.
// The volume is compressed to calm stat rows; only 3 items are "worth a look/deciding".
export const MessyServiceNowShaped: Story = {
  parameters: {
    api: {
      lint: MESSY, stats: STATS,
      history: [{ id: "j0", kind: "lint", mode: "interactive", status: "done", applied_changes: {}, created_at: new Date(Date.now() - 6e6).toISOString(), findings_count: 60 }],
    } satisfies ApiParam,
  },
  play: async ({ canvasElement }) => {
    const c = within(canvasElement);
    await userEvent.click(c.getByRole("button", { name: /check .*health/i }));
    // Calm status word (never the scary 53) + a Review CTA counting only the 3 actionable items.
    await waitFor(() => expect(c.getByText(/a couple of things worth a look/i)).toBeInTheDocument());
    expect(c.getByRole("button", { name: /review 3\b/i })).toBeInTheDocument();
    // The 35 hollow entities are ONE collapsed stat row — not a wall — until "Show all".
    expect(c.getByText(/35 of 117 entities are still just names/i)).toBeInTheDocument();
    expect(c.queryByText(/Andy Jassy/)).not.toBeInTheDocument();
    await userEvent.click(c.getByRole("button", { name: /show all 35/i }));
    await waitFor(() => expect(c.getByText(/Andy Jassy/)).toBeInTheDocument());
    // Report-only kinds never get an approve control — only the 3 actionable proposals do.
    expect(c.getAllByRole("checkbox")).toHaveLength(3);
  },
};

// A single conflicting fact — the rare, genuinely-important "worth deciding" item, surfaced with humility.
export const OneConflict: Story = {
  parameters: { api: { lint: ONE_CONFLICT, stats: STATS } satisfies ApiParam },
  play: async ({ canvasElement }) => {
    const c = within(canvasElement);
    await userEvent.click(c.getByRole("button", { name: /check .*health/i }));
    await waitFor(() => expect(c.getByText(/a couple of things worth a look/i)).toBeInTheDocument());
    expect(c.getByRole("heading", { name: /facts that seem to disagree/i })).toBeInTheDocument();
    expect(c.getByRole("button", { name: /review 1\b/i })).toBeInTheDocument();
  },
};

// The idle state before any check — plus (auth on) the subtle owner-only sharing toggle.
export const IdleWithSharingToggle: Story = {
  parameters: { api: { auth_enabled: true, lint: [] } satisfies ApiParam },
};

// Owner-managed: a non-owner (403) gets the calm "managed by the owner" note, not an error.
export const OwnerManaged: Story = {
  parameters: { api: { status: 403 } satisfies ApiParam },
  play: async ({ canvasElement }) => {
    const c = within(canvasElement);
    await userEvent.click(c.getByRole("button", { name: /check .*health/i }));
    await waitFor(() => expect(c.getByText(/managed by the brain.?s owner/i)).toBeInTheDocument());
  },
};

// The recent-activity strip renders from the maintenance history (past checks + applied fixes),
// even before a fresh scan.
export const WithRecentActivity: Story = {
  parameters: {
    api: {
      lint: [], stats: STATS,
      history: [
        { id: "j1", kind: "prune", mode: "interactive", status: "done",
          applied_changes: { applied: 3, skipped: 1 }, created_at: new Date(Date.now() - 3.6e6).toISOString(), findings_count: 8 },
        { id: "j2", kind: "lint", mode: "auto", status: "done",
          applied_changes: {}, created_at: new Date(Date.now() - 9e7).toISOString(), findings_count: 11 },
      ],
    } satisfies ApiParam,
  },
  play: async ({ canvasElement }) => {
    const c = within(canvasElement);
    await waitFor(() => expect(c.getByText(/recent activity/i)).toBeInTheDocument());
  },
};

// Tamper-evidence: a broken hash-chain reads as a CALM, honest warning (not a red error blowup) —
// a plain-English detail derived from the detector's classification, never the raw enum.
export const BrokenHistorySeal: Story = {
  parameters: {
    api: {
      lint: [], stats: STATS,
      integrity: { ok: false, verified_count: 3, legacy_count: 0, total: 5, broken_seq: 4, reason: "entry_hash_mismatch" },
    } satisfies ApiParam,
  },
  play: async ({ canvasElement }) => {
    const c = within(canvasElement);
    await waitFor(() => expect(c.getByText(/doesn.?t match its seal/i)).toBeInTheDocument());
  },
};
