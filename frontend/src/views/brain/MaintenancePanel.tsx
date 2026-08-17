import { useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import {
  ArrowRight, CheckCircle2, ChevronDown, ChevronRight, Clock3, History, Info, Loader2, Lock,
  ScrollText, ShieldAlert, ShieldCheck, Sparkles, Sprout, Stethoscope,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { AuthGate } from "@/components/auth/AuthGate";
import { EntityDot } from "@/components/patterns/EntityType";
import { toast } from "@/components/ui/toast";
import { listContainer, listItem, spring } from "@/lib/motion";
import {
  getCurationActivity, getHistoryIntegrity, getMaintenanceHistory, runLint, runPrune, setCurationShared,
} from "@/api/client";
import { getAuthConfig } from "@/api/auth";
import type {
  ApprovedFinding, Brain, BrainHealthStats, CurateActivity, MaintenanceFinding, MaintenanceJobRow,
  MaintenancePruneOutcome,
} from "@/api/types";
import {
  compositionLine, hasPermanentChange, KIND_ORDER, metaFor, outcomeReasonLabel, previewOf,
  reportDetail, statLabel, subjectOf, tierOf,
} from "./maintenanceCopy";
import type { HealthTier } from "./maintenanceCopy";

// A 403 is the owner-gate saying "not yours to run" — handled gracefully (not an error), everything
// else is a genuine failure. The client throws `Error("API ${status}: ${detail}")` with the status
// at the FRONT (client.ts), so ANCHOR the match: `API 403 …` only. A `403` buried in a detail
// string (e.g. "API 500: upstream returned 403") must NOT be misread as the owner-gate.
function isForbidden(err: unknown): boolean {
  return err instanceof Error && /^API 403\b/.test(err.message);
}

// Composite key — a finding is uniquely (kind, target_id); a node can theoretically surface under two
// kinds, so the pair is the safe key (mirrors the backend's ApprovedFinding). Doubles as the
// approve key AND the session-dismiss ("ignore for now") key.
const keyOf = (f: { kind: string; target_id: string }) => `${f.kind}␟${f.target_id}`;

type Stage = "idle" | "reviewing" | "done";

/**
 * The per-brain **Health** tab — a calm, informative "brain check-up", NOT a problem console
 * (reworked from the earlier staged flow). The Open-World Assumption is the keystone: a
 * missing / hollow / unlinked thing is the NORMAL, expected state as a brain grows — surfaced as a
 * *stat worth knowing*, never a defect. The surface reads top-down as three feeling-based tiers:
 *
 *   ① At-a-glance header — a calm status word ("Looking healthy" / "A couple of things worth a look"),
 *     never a numeric grade, + the brain's composition ("117 entities · 200 facts · 43 pages"), when
 *     it was checked, and a light trend. One primary CTA (Check / Re-scan; "Review N →" when there's
 *     something actionable).
 *   ④ Worth deciding (contradictions) — the ONE genuinely-important thing, surfaced with humility.
 *   ③ Worth a look (duplicates) — "these might be the same, merge? — or leave them" (detected-not-
 *     confirmed; the approve gate is unchanged).
 *   ② Worth knowing (hollow entities, unlinked pages, aging notes) — each a single collapsed stat row
 *     with a caveman explanation; "Show all N" expands the list. Never a wall of cards.
 *
 * Lifecycle-adaptive: an empty brain reads as a warm teaching state (no status/score); a healthy
 * brain earns a calm all-clear; a mature brain stays a calm control room of opportunities. A
 * client-side "ignore for now" declutters the current review (honestly non-persistent — re-scan
 * resurfaces). Never pushes deletion (Keep/ignore leads; the orphan-page Delete stays available but
 * de-emphasized). The safety contract is unchanged: lint is read-only; prune applies ONLY findings
 * the human explicitly approved (nothing pre-checked) and never a report-only kind; a destructive
 * apply is gated behind an explicit confirm step. Owner-gated server-side — a non-owner gets a 403,
 * rendered as a calm "managed by the owner" note.
 */
export function MaintenancePanel({ brain }: { brain: Brain }) {
  const [stage, setStage] = useState<Stage>("idle");
  const [findings, setFindings] = useState<MaintenanceFinding[]>([]);
  const [stats, setStats] = useState<BrainHealthStats | null>(null);
  const [checkedAt, setCheckedAt] = useState<string | null>(null);
  const [approved, setApproved] = useState<Set<string>>(new Set());
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [outcomes, setOutcomes] = useState<MaintenancePruneOutcome[]>([]);
  const [result, setResult] = useState<{ applied: number; skipped: number } | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [failed, setFailed] = useState(false);

  const attentionRef = useRef<HTMLDivElement>(null);
  const qc = useQueryClient();

  // Recent activity — the already-recorded MaintenanceJob history. Owner/curation-gated like
  // lint/prune; a 403 just yields no strip (the calm owner-note covers the forbidden case). The
  // most-recent row's `findings_count` powers the header trend ("down from N").
  const history = useQuery({
    queryKey: ["maintenance-history", brain.id],
    queryFn: () => getMaintenanceHistory(brain.id, 5),
    retry: false,
  });

  // Curate-activity — the who/when/why of each knowledge decision (supersede/merge/delete). Same
  // owner/curation gate as lint/prune; any failure (403/500) simply hides the feed (never an error).
  const curation = useQuery({
    queryKey: ["curation-activity", brain.id],
    queryFn: () => getCurationActivity(brain.id, 8),
    retry: false,
  });

  // Auth posture decides how a NULL-actor curate row reads: none-mode (auth off) → the single operator
  // is "you"; auth on → a NULL actor is a legacy pre-attribution row → "unattributed". Fail-safe to
  // none-mode (auth off) so we never mislabel a solo instance's own action as "unattributed".
  const authCfg = useQuery({
    queryKey: ["auth-config"], queryFn: getAuthConfig, retry: false, staleTime: Infinity,
  });
  const authEnabled = authCfg.data?.auth_enabled ?? false;

  const lint = useMutation({
    mutationFn: () => runLint(brain.id),
    onSuccess: (data) => {
      setFindings(data.findings);
      setStats(data.stats ?? null);
      setCheckedAt(new Date().toISOString());
      setApproved(new Set());
      setDismissed(new Set());
      setStage("reviewing");
    },
    onError: (err) => { if (isForbidden(err)) setForbidden(true); else setFailed(true); },
  });

  const prune = useMutation({
    mutationFn: (payload: ApprovedFinding[]) => runPrune(brain.id, payload),
    onSuccess: (data) => {
      setResult({ applied: data.applied, skipped: data.skipped });
      setOutcomes(data.outcomes ?? []);
      setApproved(new Set());
      setConfirmOpen(false);
      setStage("done");
      toast(
        data.applied > 0
          ? `Applied ${data.applied} change${data.applied === 1 ? "" : "s"}.`
          : "Nothing was changed.",
        data.applied > 0 ? "ok" : "info",
      );
      qc.invalidateQueries({ queryKey: ["maintenance-history", brain.id] });
      // A prune records curate events (supersede/merge/delete) → refresh the activity feed too.
      qc.invalidateQueries({ queryKey: ["curation-activity", brain.id] });
      lint.mutate();   // re-scan so the review reflects the new state.
    },
    onError: (err) => {
      setConfirmOpen(false);
      if (isForbidden(err)) setForbidden(true); else setFailed(true);
    },
  });

  // Fresh user-initiated check — clear any prior result/errors first (the prune re-run does NOT).
  const check = () => {
    setResult(null); setOutcomes([]); setForbidden(false); setFailed(false); lint.mutate();
  };

  const toggle = (f: MaintenanceFinding) => {
    setApproved((prev) => {
      const next = new Set(prev);
      const k = keyOf(f);
      if (next.has(k)) next.delete(k); else next.add(k);
      return next;
    });
  };

  // "Ignore for now" — a session-level declutter (honestly non-persistent; a re-scan resurfaces it).
  const dismiss = (f: MaintenanceFinding) => {
    setDismissed((prev) => new Set(prev).add(keyOf(f)));
    // If it was approved, dropping it from view drops it from the pending apply too.
    setApproved((prev) => {
      if (!prev.has(keyOf(f))) return prev;
      const next = new Set(prev); next.delete(keyOf(f)); return next;
    });
  };
  const dismissMany = (items: MaintenanceFinding[]) => {
    setDismissed((prev) => { const next = new Set(prev); for (const f of items) next.add(keyOf(f)); return next; });
    setApproved((prev) => {
      const next = new Set(prev); for (const f of items) next.delete(keyOf(f)); return next;
    });
  };

  // Only what's still visible (not dismissed this session) drives the whole read + the header counts.
  const visible = useMemo(() => findings.filter((f) => !dismissed.has(keyOf(f))), [findings, dismissed]);

  const approvedFindings = useMemo(
    () => visible.filter((f) => metaFor(f.kind).actionable && approved.has(keyOf(f))),
    [visible, approved],
  );

  const apply = () => {
    if (prune.isPending) return;
    const payload: ApprovedFinding[] = approvedFindings.map((f) => ({ kind: f.kind, target_id: f.target_id }));
    if (payload.length === 0) return;
    prune.mutate(payload);
  };

  // Group the visible findings by tier, ordered within each tier by KIND_ORDER.
  const tierGroups = useMemo(() => {
    const out: Record<HealthTier, { kind: string; items: MaintenanceFinding[] }[]> = {
      worth_deciding: [], worth_a_look: [], worth_knowing: [],
    };
    for (const kind of KIND_ORDER) {
      const items = visible.filter((f) => f.kind === kind);
      if (items.length) out[tierOf(kind)].push({ kind, items });
    }
    return out;
  }, [visible]);

  // Bulk select: the "primary" actionable review items — everything in worth_deciding + worth_a_look
  // (the proposal cards with checkboxes), which are all actionable by definition. Deliberately EXCLUDES
  // the de-emphasized orphan-page ghost-deletes (worth_knowing), so "Select all" governs the SAME set
  // the header's "Review N" counts — never a surprise bulk page-delete.
  const primaryActionable = useMemo(
    () => [...tierGroups.worth_deciding, ...tierGroups.worth_a_look].flatMap((g) => g.items),
    [tierGroups],
  );
  const allSelected = primaryActionable.length > 0 && primaryActionable.every((f) => approved.has(keyOf(f)));
  const toggleSelectAll = () => {
    setApproved((prev) => {
      const next = new Set(prev);
      for (const f of primaryActionable) { if (allSelected) next.delete(keyOf(f)); else next.add(keyOf(f)); }
      return next;
    });
  };

  const attentionCount = tierGroups.worth_deciding.reduce((n, g) => n + g.items.length, 0)
    + tierGroups.worth_a_look.reduce((n, g) => n + g.items.length, 0);
  const healthy = attentionCount === 0;
  const scanned = stage !== "idle";
  const scanning = lint.isPending;
  const hasApprovals = approved.size > 0;
  // The ApplyBar denominator is COHERENT with the header's "Review N": it counts the SAME
  // worth_deciding + worth_a_look set (attentionCount), never the de-emphasized orphan-page deletes
  // that sit hidden inside a collapsed worth_knowing row (those used to inflate it to a scary "of 15"
  // beside the header's "3"). Orphans stay individually approvable via their ghost Delete link;
  // approving one nudges the denominator up (Math.max) so the bar never reads "X of <X".
  const suggestedCount = Math.max(attentionCount, approved.size);
  const rows = history.data ?? [];
  const curateRows = curation.data ?? [];

  // Empty brain = a scan with zero content. A warm teaching state (no status, no score) — never a
  // scary wall of zeros. Guarded on `stats` so an older backend (no stats) falls through to normal.
  const isEmptyBrain = scanned && !scanning && !!stats
    && stats.entities === 0 && stats.facts === 0 && stats.pages === 0 && stats.sources === 0;

  // A plain trend from the previous run's recorded finding-count (omit when there's no prior / no
  // change / an old backend row without the count).
  const prevCount = rows[0]?.findings_count;
  const trend = (typeof prevCount === "number" && prevCount !== findings.length)
    ? (findings.length < prevCount ? `down from ${prevCount}` : `up from ${prevCount}`)
    : null;

  const scrollToAttention = () => attentionRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });

  // The calm owner-gate — a 403 = "not yours to run", never an error.
  if (forbidden) {
    return (
      <div className="mx-auto max-w-[720px] px-5 pb-16 pt-6">
        <div className="flex items-start gap-3 rounded-[var(--radius)] border border-border bg-card p-3.5">
          <Lock className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
          <p className="flex-1 text-sm leading-relaxed text-ink-soft">
            Maintenance is managed by the brain’s owner. Ask them to run a health check, or to let
            write-collaborators run one for this brain.
          </p>
        </div>
      </div>
    );
  }

  return (
    // Centered, max-width column matching the sibling tabs (Settings' `mx-auto max-w-[720px]`) so the
    // Health tab doesn't stretch full-window — consistent with Settings/Wiki; 720px is also the width
    // the cards were designed against. `space-y-4` keeps the inter-card rhythm.
    <div className="mx-auto max-w-[720px] space-y-4 px-5 pb-16 pt-6">
      {/* IDLE (before the first check) — a calm invitation, not a wall. Also carries the scanning
          progress for the very first scan (stage stays "idle" until lint resolves). */}
      {!scanned && (
        <ScanIntro scanning={scanning} onScan={check} lastRun={rows[0]} />
      )}

      {/* SCANNED — the lifecycle-aware read (the header persists + shows progress on a re-scan). */}
      {scanned && (
        isEmptyBrain ? (
          <EmptyBrainState scanning={scanning} onRescan={check} />
        ) : (
          <>
            <HealthHeader
              healthy={healthy}
              stats={stats}
              checkedAt={checkedAt}
              trend={trend}
              attentionCount={attentionCount}
              scanning={scanning}
              onRescan={check}
              onReview={scrollToAttention}
            />

            <AnimatePresence>
              {result && <ResultSummary result={result} outcomes={outcomes} />}
            </AnimatePresence>

            {/* The earned all-clear — only when nothing at all turned up (a genuinely tidy brain). */}
            {visible.length === 0 && !scanning && <AllClearState stats={stats} />}

            {/* ④ + ③ — the actionable tiers (contradictions, then duplicates): approve-and-apply cards. */}
            {(tierGroups.worth_deciding.length > 0 || tierGroups.worth_a_look.length > 0) && (
              <div ref={attentionRef} className="space-y-3 scroll-mt-4">
                {[...tierGroups.worth_deciding, ...tierGroups.worth_a_look].map((g) => (
                  <AttentionGroup
                    key={g.kind}
                    kind={g.kind}
                    items={g.items}
                    approved={approved}
                    onToggle={toggle}
                    onDismiss={dismiss}
                  />
                ))}
              </div>
            )}

            {/* The action bar — placed right under the review items it governs. Shows when there are
                review items to select (attentionCount) OR anything's already approved (e.g. an
                orphan-page delete marked via its ghost link, an item that isn't in the attention tiers)
                — so the "Select all" toggle is available from a cold start AND the orphan-delete flow
                can still reach Review & apply. */}
            {(attentionCount > 0 || hasApprovals) && (
              <ApplyBar
                approvedCount={approved.size}
                suggestedCount={suggestedCount}
                allSelected={allSelected}
                selectableCount={primaryActionable.length}
                onToggleAll={toggleSelectAll}
                disabled={!hasApprovals || prune.isPending}
                onReview={() => setConfirmOpen(true)}
              />
            )}

            {/* ② Worth knowing — calm stats, each a single collapsed row (never a wall). */}
            {tierGroups.worth_knowing.length > 0 && (
              <div className="space-y-3">
                {tierGroups.worth_knowing.map((g) => (
                  <WorthKnowingGroup
                    key={g.kind}
                    kind={g.kind}
                    items={g.items}
                    stats={stats}
                    approved={approved}
                    onToggleApprove={toggle}
                    onDismiss={dismiss}
                    onDismissAll={() => dismissMany(g.items)}
                  />
                ))}
              </div>
            )}

          </>
        )
      )}

      {/* A genuine failure (not the 403 owner-gate) — calm, retryable; shown whether or not a prior
          scan succeeded (a lint error never reaches the scanned block). */}
      {failed && (
        <p className="text-xs text-destructive">Couldn’t run maintenance right now. Try again.</p>
      )}

      {/* Recent activity — the already-recorded history (calm; hidden when empty). */}
      {rows.length > 0 && <RecentRuns rows={rows} />}

      {/* Curation activity — who changed what, and when (the knowledge-decision audit). Hidden when
          empty or when the gated read fails, so it never shows a broken/forbidden strip. */}
      {curateRows.length > 0 && <CurationActivity rows={curateRows} authEnabled={authEnabled} />}

      {/* Tamper-evidence: an ambient "History verified ✓" seal caps the audit cluster. Own gated
          fetch (owner/curation), quiet by default; a broken chain reads as a calm honest warning. */}
      <HistoryIntegritySeal brain={brain} />

      {/* CONFIRM — an explicit, honest summary before any change lands. */}
      <ConfirmApplyDialog
        open={confirmOpen}
        onOpenChange={setConfirmOpen}
        brainName={brain.name}
        findings={approvedFindings}
        pending={prune.isPending}
        onConfirm={apply}
      />

      {/* Owner-only, secondary: let write-collaborators also run maintenance. Sharing-only, behind
          the AuthGate (hidden single-operator) AND hidden when the brain was shared to me. */}
      {!brain.shared && (
        <AuthGate>
          <CurationSharedToggle brain={brain} />
        </AuthGate>
      )}
    </div>
  );
}

/* ------------------------------------------------------ the scanning progress strip (shared) */
function ScanProgress() {
  return (
    <motion.div
      initial={{ opacity: 0, height: 0 }}
      animate={{ opacity: 1, height: "auto" }}
      exit={{ opacity: 0, height: 0 }}
      transition={spring}
      className="mt-3 overflow-hidden"
    >
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-primary/15">
        <motion.div
          className="h-full w-1/3 rounded-full bg-primary/70"
          animate={{ x: ["-120%", "320%"] }}
          transition={{ duration: 1.1, repeat: Infinity, ease: "easeInOut" }}
        />
      </div>
      <p className="mt-1.5 text-[11.5px] text-muted-foreground">
        Taking a calm look at entities, facts, pages, and links…
      </p>
    </motion.div>
  );
}

/* ------------------------------------------------------------------ the idle invitation (pre-scan) */
function ScanIntro({
  scanning, onScan, lastRun,
}: {
  scanning: boolean; onScan: () => void; lastRun?: MaintenanceJobRow;
}) {
  return (
    <div className="edge-highlight overflow-hidden rounded-[var(--radius)] border border-border bg-card p-4 shadow-sm">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <span className="grid size-9 shrink-0 place-items-center rounded-full bg-primary-soft text-primary">
            <Stethoscope className="size-4" aria-hidden />
          </span>
          <div className="min-w-0">
            <h3 className="text-sm font-semibold">Brain check-up</h3>
            <p className="mt-0.5 text-[13px] leading-relaxed text-ink-soft">
              A calm look at what’s in this brain — what it has learned, and the few things that might
              be worth a glance. Checking changes nothing; you decide what, if anything, to do.
            </p>
            {lastRun && !scanning && (
              <p className="mt-1.5 flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
                <Clock3 className="size-3" aria-hidden />
                Last checked {relativeTime(lastRun.created_at)}
              </p>
            )}
          </div>
        </div>
        <Button
          size="sm"
          variant="default"
          disabled={scanning}
          onClick={onScan}
          className="shrink-0 max-sm:h-11 max-sm:w-full"
        >
          {scanning
            ? <><Loader2 className="size-3.5 animate-spin" aria-hidden /> Checking…</>
            : <><Stethoscope className="size-3.5" aria-hidden /> Check this brain’s health</>}
        </Button>
      </div>
      <AnimatePresence>{scanning && <ScanProgress />}</AnimatePresence>
    </div>
  );
}

/* ------------------------------------------------------------------ ① the at-a-glance header (hero) */
function HealthHeader({
  healthy, stats, checkedAt, trend, attentionCount, scanning, onRescan, onReview,
}: {
  healthy: boolean;
  stats: BrainHealthStats | null;
  checkedAt: string | null;
  trend: string | null;
  attentionCount: number;
  scanning: boolean;
  onRescan: () => void;
  onReview: () => void;
}) {
  return (
    <div className="edge-highlight overflow-hidden rounded-[var(--radius)] border border-border bg-card p-4 shadow-sm">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          {/* Status is a calm vibe, never a numeric grade — the dot is paired with an explicit word
              (never colour alone). */}
          <span
            className={"mt-1.5 size-2.5 shrink-0 rounded-full " + (healthy ? "bg-success" : "bg-warn")}
            aria-hidden
          />
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-foreground">
              {healthy ? "Looking healthy" : "A couple of things worth a look"}
            </h3>
            <p className="mt-0.5 text-[12px] leading-relaxed text-muted-foreground">
              {stats && <span className="text-ink-soft">{compositionLine(stats)}</span>}
              {stats && " · "}
              checked {checkedAt ? relativeTime(checkedAt) : "just now"}
              {trend && <> · {trend}</>}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2 max-sm:w-full">
          {attentionCount > 0 && (
            <Button size="sm" variant="default" onClick={onReview} className="max-sm:h-11 max-sm:flex-1">
              Review {attentionCount}
              <ArrowRight className="size-3.5" aria-hidden />
            </Button>
          )}
          <Button
            size="sm"
            variant={attentionCount > 0 ? "outline" : "default"}
            disabled={scanning}
            onClick={onRescan}
            className="max-sm:h-11 max-sm:flex-1"
          >
            {scanning
              ? <><Loader2 className="size-3.5 animate-spin" aria-hidden /> Checking…</>
              : <><Stethoscope className="size-3.5" aria-hidden /> Re-scan</>}
          </Button>
        </div>
      </div>
      <AnimatePresence>{scanning && <ScanProgress />}</AnimatePresence>
    </div>
  );
}

/* ------------------------------------------------ ④/③ an actionable group (contradictions / dups) */
function AttentionGroup({
  kind, items, approved, onToggle, onDismiss,
}: {
  kind: string;
  items: MaintenanceFinding[];
  approved: Set<string>;
  onToggle: (f: MaintenanceFinding) => void;
  onDismiss: (f: MaintenanceFinding) => void;
}) {
  const meta = metaFor(kind);
  const Icon = meta.icon;
  const [showAll, setShowAll] = useState(false);
  // Progressive disclosure: a big actionable group peeks the first 3, the rest behind a two-way
  // "Show all N" toggle (expandable AND re-collapsible — matching the worth-knowing rows).
  const PEEK = 3;
  const collapsible = items.length > 5;
  const shown = showAll || !collapsible ? items : items.slice(0, PEEK);
  const worthDeciding = meta.tier === "worth_deciding";
  return (
    <section
      className={
        "rounded-[var(--radius)] border bg-card p-3.5 " +
        (worthDeciding ? "border-warn/35" : "border-border")
      }
    >
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <Icon className={"size-4 shrink-0 " + (worthDeciding ? "text-warn" : "text-muted-foreground")} aria-hidden />
        <h3 className="text-[13.5px] font-semibold">{meta.heading}</h3>
        <Badge variant={worthDeciding ? "warn" : "secondary"} className="text-[10px]">{items.length}</Badge>
      </div>
      <p className="mb-2.5 text-[12px] leading-relaxed text-muted-foreground">{meta.explain}</p>
      <motion.ul variants={listContainer} initial="hidden" animate="show" className="space-y-2">
        <AnimatePresence initial={false}>
          {shown.map((f) => (
            <ProposalCard
              key={keyOf(f)}
              finding={f}
              checked={approved.has(keyOf(f))}
              onToggle={onToggle}
              onDismiss={onDismiss}
            />
          ))}
        </AnimatePresence>
      </motion.ul>
      {collapsible && (
        <Button
          variant="ghost"
          size="sm"
          className="mt-2 text-muted-foreground"
          aria-expanded={showAll}
          onClick={() => setShowAll((s) => !s)}
        >
          {showAll ? "Hide" : `Show all ${items.length}`}
          <ChevronDown className={"size-3.5 transition-transform " + (showAll ? "rotate-180" : "")} aria-hidden />
        </Button>
      )}
    </section>
  );
}

/* An actionable finding: plain-language before→after + an approve checkbox + a quiet "ignore for now". */
function ProposalCard({
  finding, checked, onToggle, onDismiss,
}: {
  finding: MaintenanceFinding;
  checked: boolean;
  onToggle: (f: MaintenanceFinding) => void;
  onDismiss: (f: MaintenanceFinding) => void;
}) {
  const meta = metaFor(finding.kind);
  const preview = previewOf(finding);
  const verbId = `mnt-verb-${keyOf(finding)}`;
  const previewId = `mnt-preview-${keyOf(finding)}`;
  return (
    <motion.li
      variants={listItem}
      layout
      exit={{ opacity: 0, x: 12, transition: { duration: 0.16 } }}
      className={
        "flex items-start gap-3 rounded-[10px] border p-3 transition-colors " +
        (checked ? "border-primary/45 bg-primary-soft/40" : "border-border/70 bg-card")
      }
    >
      {/* The approve control is labelled by BOTH the verb AND this finding's own preview summary, so
          a screen-reader user toggling one of several checkboxes hears WHICH change. */}
      <Checkbox
        className="mt-0.5"
        aria-labelledby={`${verbId} ${previewId}`}
        checked={checked}
        onCheckedChange={() => onToggle(finding)}
      />
      <div className="min-w-0 flex-1">
        <p id={previewId} className="text-[13px] font-medium leading-snug text-foreground">
          {preview?.summary ?? subjectOf(finding)}
        </p>
        {/* A vocabulary type-pair reads clearest as two colored chips (colored by the shared
            EntityType palette via typeColorVar), so the merge target/source are visible at a glance. */}
        {finding.kind === "duplicate_type" && (
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[12px] text-ink-soft">
            <EntityDot type={subjectOf(finding)} />
            <span className="font-medium">{subjectOf(finding)}</span>
            <ArrowRight className="size-3 shrink-0 text-muted-foreground" aria-hidden />
            <EntityDot type={finding.related_label || ""} />
            <span className="font-medium">{finding.related_label}</span>
          </div>
        )}
        {preview && (preview.keeps || preview.changes) && (
          <div className="mt-1.5 space-y-1">
            {preview.keeps && (
              <p className="flex items-start gap-1.5 text-[12px] leading-relaxed text-ink-soft">
                <CheckCircle2 className="mt-0.5 size-3 shrink-0 text-success" aria-hidden />
                {preview.keeps}
              </p>
            )}
            {preview.changes && (
              <p className="flex items-start gap-1.5 text-[12px] leading-relaxed text-ink-soft">
                <ArrowRight className="mt-0.5 size-3 shrink-0 text-warn" aria-hidden />
                {preview.changes}
              </p>
            )}
          </div>
        )}
        <button
          type="button"
          onClick={() => onDismiss(finding)}
          className="mt-1.5 text-[11px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        >
          Ignore for now
        </button>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1">
        <Badge id={verbId} variant="softAccent" className="text-[10px]">{meta.verb}</Badge>
        <span className="text-[10px] text-muted-foreground">
          {meta.reversible ? "reversible" : "permanent"}
        </span>
      </div>
    </motion.li>
  );
}

/* ------------------------------------------------ ② a "worth knowing" group — one calm collapsed row */
function WorthKnowingGroup({
  kind, items, stats, approved, onToggleApprove, onDismiss, onDismissAll,
}: {
  kind: string;
  items: MaintenanceFinding[];
  stats: BrainHealthStats | null;
  approved: Set<string>;
  onToggleApprove: (f: MaintenanceFinding) => void;
  onDismiss: (f: MaintenanceFinding) => void;
  onDismissAll: () => void;
}) {
  const meta = metaFor(kind);
  const Icon = meta.icon;
  const [open, setOpen] = useState(false);
  return (
    <section className="rounded-[var(--radius)] border border-border bg-card p-3.5">
      <div className="flex items-start gap-3">
        <span className="grid size-8 shrink-0 place-items-center rounded-full bg-muted text-muted-foreground">
          <Icon className="size-4" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[13px] font-medium leading-snug text-foreground">
            {statLabel(kind, items.length, stats)}
          </p>
          <p className="mt-0.5 text-[12px] leading-relaxed text-muted-foreground">{meta.explain}</p>
        </div>
        <Button
          variant="ghost"
          size="sm"
          className="shrink-0 text-muted-foreground"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          {open ? "Hide" : `Show all ${items.length}`}
          <ChevronDown className={"size-3.5 transition-transform " + (open ? "rotate-180" : "")} aria-hidden />
        </Button>
      </div>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={spring}
            className="overflow-hidden"
          >
            <ul className="mt-3 max-h-72 space-y-1.5 overflow-y-auto pr-1">
              {items.map((f) => (
                <WorthKnowingItem
                  key={keyOf(f)}
                  finding={f}
                  markedDelete={approved.has(keyOf(f))}
                  onToggleApprove={onToggleApprove}
                  onDismiss={onDismiss}
                />
              ))}
            </ul>
            <div className="mt-2 flex justify-end">
              <button
                type="button"
                onClick={onDismissAll}
                className="text-[11px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                Ignore all for now
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}

/* One "worth knowing" item. Report-only kinds are purely informational (no approve control). An
 * unlinked page keeps a de-emphasized Delete (behind Keep/ignore — never pushed): choosing it routes
 * through the SAME approve → confirm → apply flow. Everything can be "ignored for now". */
function WorthKnowingItem({
  finding, markedDelete, onToggleApprove, onDismiss,
}: {
  finding: MaintenanceFinding;
  markedDelete: boolean;
  onToggleApprove: (f: MaintenanceFinding) => void;
  onDismiss: (f: MaintenanceFinding) => void;
}) {
  const meta = metaFor(finding.kind);
  return (
    <motion.li
      variants={listItem}
      layout
      className={
        "flex items-start gap-2.5 rounded-[10px] border p-2.5 text-[12.5px] leading-relaxed " +
        (markedDelete ? "border-warn/40 bg-warn-soft text-ink-soft" : "border-dashed border-border/70 bg-card/50 text-ink-soft")
      }
    >
      <Info className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden />
      <span className="min-w-0 flex-1 break-words">
        {reportDetail(finding)}
        {markedDelete && <span className="ml-1 text-[11px] font-medium text-warn">· will delete on apply</span>}
      </span>
      <div className="flex shrink-0 items-center gap-2.5">
        <button
          type="button"
          onClick={() => onDismiss(finding)}
          className="text-[11px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        >
          Ignore for now
        </button>
        {/* Unlinked pages only: a quiet, de-emphasized Delete (Keep leads — deletion is never pushed). */}
        {meta.actionable && (
          <button
            type="button"
            onClick={() => onToggleApprove(finding)}
            className="text-[11px] text-muted-foreground underline-offset-2 hover:text-warn hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            {markedDelete ? "Keep it" : "Delete"}
          </button>
        )}
      </div>
    </motion.li>
  );
}

/* ------------------------------------------------------------------ the apply bar (review → confirm) */
function ApplyBar({
  approvedCount, suggestedCount, allSelected, selectableCount, onToggleAll, disabled, onReview,
}: {
  approvedCount: number; suggestedCount: number; allSelected: boolean; selectableCount: number;
  onToggleAll: () => void; disabled: boolean; onReview: () => void;
}) {
  return (
    <div className="flex flex-col gap-3 rounded-[var(--radius)] border border-border bg-card p-3.5 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {selectableCount > 1 && (
          // One-click bulk select/deselect over the review items — the label carries the state (no
          // colour-alone), and it stays subtle (a terracotta text affordance, not a second CTA).
          <button
            type="button"
            onClick={onToggleAll}
            aria-pressed={allSelected}
            className="rounded-[6px] text-xs font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            {allSelected ? "Deselect all" : `Select all ${selectableCount}`}
          </button>
        )}
        <p className="text-xs leading-relaxed text-muted-foreground">
          {approvedCount > 0
            ? <>You’ve chosen <b className="text-foreground">{approvedCount}</b> of {suggestedCount} suggested {suggestedCount === 1 ? "change" : "changes"}. Review before applying.</>
            : <>Nothing chosen yet — tick the fixes to apply.</>}
        </p>
      </div>
      <Button
        size="sm"
        variant="default"
        disabled={disabled}
        onClick={onReview}
        className="shrink-0 max-sm:h-11 max-sm:w-full"
      >
        Review &amp; apply {approvedCount > 0 ? `(${approvedCount})` : ""}
        <ChevronRight className="size-3.5" aria-hidden />
      </Button>
    </div>
  );
}

/* ------------------------------------------------------------------ the confirm step (before apply) */
function ConfirmApplyDialog({
  open, onOpenChange, brainName, findings, pending, onConfirm,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  brainName: string;
  findings: MaintenanceFinding[];
  pending: boolean;
  onConfirm: () => void;
}) {
  const permanent = hasPermanentChange(findings.map((f) => f.kind));
  const count = findings.length;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Apply {count} {count === 1 ? "change" : "changes"} to “{brainName}”?</DialogTitle>
          <DialogDescription>
            Here’s exactly what will change. Only the changes you chose are included.
          </DialogDescription>
        </DialogHeader>

        <ul className="max-h-64 space-y-2 overflow-y-auto pr-1">
          {findings.map((f) => {
            const preview = previewOf(f);
            const meta = metaFor(f.kind);
            return (
              <li key={keyOf(f)} className="flex items-start gap-2.5 rounded-[10px] border border-border bg-card p-2.5">
                <Badge variant="softAccent" className="mt-0.5 shrink-0 text-[10px]">{meta.verb}</Badge>
                <span className="min-w-0 flex-1 text-[12.5px] leading-relaxed text-ink-soft">
                  {preview?.summary ?? subjectOf(f)}
                </span>
              </li>
            );
          })}
        </ul>

        <div
          className={
            "flex items-start gap-2.5 rounded-[10px] border p-3 text-[12.5px] leading-relaxed " +
            (permanent
              ? "border-warn/35 bg-warn-soft text-ink-soft"
              : "border-info/30 bg-info/10 text-ink-soft")
          }
        >
          {permanent
            ? <>
                <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-warn" aria-hidden />
                <span>Some of these (merges and deletes) are <b>permanent</b> and can’t be undone.
                  Superseding a fact is reversible.</span>
              </>
            : <>
                <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-info" aria-hidden />
                <span>These changes are <b>reversible</b> — superseded facts can be brought back.</span>
              </>}
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button variant={permanent ? "danger" : "default"} disabled={pending || count === 0} onClick={onConfirm}>
            {pending && <Loader2 className="size-4 animate-spin" aria-hidden />}
            Apply {count} {count === 1 ? "change" : "changes"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ the result summary (after apply) */
function ResultSummary({
  result, outcomes,
}: {
  result: { applied: number; skipped: number }; outcomes: MaintenancePruneOutcome[];
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0 }}
      transition={spring}
      className="rounded-[var(--radius)] border border-success/30 bg-success-soft p-3.5"
    >
      <div className="flex items-center gap-2">
        <Sparkles className="size-4 shrink-0 text-success" aria-hidden />
        <p className="text-sm font-medium text-foreground">
          Applied {result.applied}, skipped {result.skipped}.
        </p>
      </div>
      {outcomes.length > 0 && (
        <ul className="mt-2 space-y-1">
          {outcomes.map((o) => (
            <li key={`${o.kind}␟${o.target_id}`} className="flex items-start gap-2 text-[12px] leading-relaxed text-ink-soft">
              {o.applied
                ? <CheckCircle2 className="mt-0.5 size-3 shrink-0 text-success" aria-hidden />
                : <Info className="mt-0.5 size-3 shrink-0 text-muted-foreground" aria-hidden />}
              <span className="min-w-0 flex-1 break-words">
                {o.subject ? <b className="font-medium text-foreground">{o.subject}</b> : null}
                {o.subject ? " — " : null}
                {outcomeReasonLabel(o.reason)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </motion.div>
  );
}

/* ------------------------------------------------------------ the earned all-clear (healthy brain) */
function AllClearState({ stats }: { stats: BrainHealthStats | null }) {
  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.98 }}
      animate={{ opacity: 1, scale: 1 }}
      exit={{ opacity: 0 }}
      transition={spring}
      className="flex flex-col items-center gap-2 rounded-[var(--radius)] border border-success/30 bg-success-soft px-4 py-8 text-center"
    >
      <span className="grid size-11 place-items-center rounded-full bg-success/15 text-success">
        <CheckCircle2 className="size-5" aria-hidden />
      </span>
      <p className="text-sm font-medium text-foreground">Nothing needs your attention</p>
      <p className="max-w-sm text-[13px] leading-relaxed text-ink-soft">
        {stats && (stats.facts > 0 || stats.entities > 0)
          ? <>{compositionLine(stats)} — nothing conflicting, nothing duplicated, nothing stale. A brain doesn’t need to be “complete” to be healthy.</>
          : <>No conflicts, no duplicates, nothing stale turned up. A brain doesn’t need to be “complete” to be healthy.</>}
      </p>
    </motion.div>
  );
}

/* ------------------------------------------------------------ the empty-brain teaching state */
function EmptyBrainState({ scanning, onRescan }: { scanning: boolean; onRescan: () => void }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={spring}
      className="flex flex-col items-center gap-3 rounded-[var(--radius)] border border-border bg-card px-4 py-9 text-center"
    >
      <span className="grid size-12 place-items-center rounded-full bg-primary-soft text-primary">
        <Sprout className="size-6" aria-hidden />
      </span>
      <p className="text-sm font-medium text-foreground">Your brain is empty — exactly where every brain starts</p>
      <p className="max-w-sm text-[13px] leading-relaxed text-ink-soft">
        Add your first source and stoa keeps it in shape as it grows. This is where you’ll see a calm
        check-up — what your brain has learned, and the few things worth a glance.
      </p>
      <Button variant="ghost" size="sm" disabled={scanning} onClick={onRescan} className="mt-1 text-muted-foreground">
        {scanning ? <><Loader2 className="size-3.5 animate-spin" aria-hidden /> Checking…</> : "Check again"}
      </Button>
    </motion.div>
  );
}

/* ------------------------------------------------------------------ recent activity */
function RecentRuns({ rows }: { rows: MaintenanceJobRow[] }) {
  return (
    <section className="rounded-[var(--radius)] border border-border bg-card p-3.5">
      <div className="mb-2 flex items-center gap-2">
        <History className="size-3.5 text-muted-foreground" aria-hidden />
        <h3 className="text-[12.5px] font-semibold text-ink-soft">Recent activity</h3>
      </div>
      <ul className="space-y-1.5">
        {rows.map((r) => {
          const applied = r.applied_changes?.applied ?? 0;
          const skipped = r.applied_changes?.skipped ?? 0;
          return (
            <li key={r.id} className="flex items-center justify-between gap-2 text-[12px]">
              <span className="flex min-w-0 items-center gap-2">
                <Badge variant={r.kind === "prune" ? "softAccent" : "secondary"} className="text-[10px] capitalize">
                  {r.kind === "prune" ? "Applied fixes" : "Health check"}
                </Badge>
                {r.kind === "prune" && (
                  <span className="truncate text-muted-foreground">
                    {applied} applied{skipped ? `, ${skipped} skipped` : ""}
                  </span>
                )}
              </span>
              <span className="shrink-0 text-muted-foreground">{relativeTime(r.created_at)}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/* ------------------------------------------------------------- curation activity (who/when/why) */
/**
 * The knowledge-decision audit feed: one row per curate Event (supersede / merge / delete) with the
 * server-built human summary, the acting person, and when. Makes the per-decision attribution VISIBLE
 * (backend capability → smooth-by-default UI). Owner/curation-gated upstream, so the panel only ever
 * renders this for a viewer allowed to see it. A NULL actor is never blank: none-mode → "you"; an
 * auth-on instance's legacy (pre-attribution) row → "unattributed". Mobile-good: the meta line wraps.
 */
function CurationActivity({ rows, authEnabled }: { rows: CurateActivity[]; authEnabled: boolean }) {
  return (
    <section className="rounded-[var(--radius)] border border-border bg-card p-3.5">
      <div className="mb-1.5 flex items-center gap-2">
        <ScrollText className="size-3.5 text-muted-foreground" aria-hidden />
        <h3 className="text-[12.5px] font-semibold text-ink-soft">Curation activity</h3>
      </div>
      <p className="mb-2.5 text-[11.5px] leading-relaxed text-muted-foreground">
        Who changed what, and when — every merge, superseded fact, and deleted page is recorded here.
      </p>
      <ul className="space-y-2.5">
        {rows.map((r, i) => {
          const who = r.actor?.name ?? (authEnabled ? "unattributed" : "you");
          return (
            <li key={`${r.at}-${i}`} className="border-l-2 border-border/70 pl-2.5">
              <p className="text-[12.5px] leading-relaxed text-ink-soft break-words">{r.summary}</p>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11px] text-muted-foreground">
                <span className="font-medium text-foreground/85">{who}</span>
                <span className="opacity-50" aria-hidden>·</span>
                <span>{relativeTime(r.at)}</span>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/* ------------------------------------------------------------- the tamper-evident history seal */
/**
 * Plain-language, HONEST tooltip copy for the seal. Deliberately scoped to tamper-EVIDENT (not
 * tamper-proof): the chain lets us DETECT edits/deletes/reorders after the fact — it can't PREVENT
 * them. We also never claim "nothing changed after it was shared" (a shared brain keeps evolving; the
 * seal only proves the recorded history is internally consistent). Exported so a test can assert the
 * scoping stays honest.
 */
export const HISTORY_INTEGRITY_COPY =
  "Every change to this brain is chained with a tamper-evident seal. “Verified” means the brain’s " +
  "history is internally consistent — nothing has been edited, deleted, or reordered since it was sealed.";

/** Turn the detector's classification enum into a plain-English, jargon-free line (no raw enum ever
 *  reaches the user — mirrors maintenanceCopy's plain-language contract). */
function integrityReasonLabel(reason: string): string {
  switch (reason) {
    case "entry_hash_mismatch": return "A recorded change looks like it was edited after it was sealed.";
    case "sequence_gap": return "A recorded change looks like it was removed.";
    case "duplicate_seq": return "A recorded change looks like it was duplicated or reordered.";
    case "broken_link": return "A recorded change looks like it was inserted or reordered.";
    default: return "The recorded history no longer lines up with its seal.";
  }
}

/**
 * The ambient trust signal for the Health tab: a quiet "History verified ✓" when the brain's
 * per-brain hash-chain recomputes intact, or a CALM, honest warning when it doesn't (never a red
 * error blowup). It's deliberately low-noise — an ambient signal, not a call to action. Owner/
 * curation-gated server-side (same gate as the curate feed): a 403 renders the tab's calm "managed by
 * the owner" note; any other failure degrades silently (the signal simply hides); loading stays
 * invisible (no spinner). A brand-new brain (total 0) reports ok and reads as verified. The hover
 * tooltip explains the tamper-EVIDENT seal in plain language without overclaiming.
 */
function HistoryIntegritySeal({ brain }: { brain: Brain }) {
  const q = useQuery({
    queryKey: ["history-integrity", brain.id],
    queryFn: () => getHistoryIntegrity(brain.id),
    retry: false,
  });

  if (q.error) {
    // 403 = the owner-gate — reuse the tab's calm handling (a quiet note, never an error).
    if (isForbidden(q.error)) {
      return (
        <div className="flex items-center gap-2.5 rounded-[var(--radius)] border border-border bg-card px-3.5 py-2.5">
          <ShieldCheck className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
          <p className="text-[12px] leading-relaxed text-ink-soft">
            History verification is managed by the brain’s owner.
          </p>
        </div>
      );
    }
    return null;   // any other failure degrades silently — an ambient signal never adds noise.
  }
  if (!q.data) return null;   // loading / no data yet — stay invisible (no spinner).

  const verified = q.data.ok;

  return (
    <div
      className={
        "flex flex-col gap-1.5 rounded-[var(--radius)] border px-3.5 py-2.5 " +
        (verified ? "border-border bg-card" : "border-warn/35 bg-warn-soft")
      }
    >
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            type="button"
            className="inline-flex w-fit cursor-help items-center gap-1.5 rounded-[8px] text-left text-[12.5px] font-medium text-ink-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            {verified ? (
              <>
                <ShieldCheck className="size-3.5 shrink-0 text-success" aria-hidden />
                History verified
                <CheckCircle2 className="size-3 shrink-0 text-success" aria-hidden />
              </>
            ) : (
              <>
                <ShieldAlert className="size-3.5 shrink-0 text-warn" aria-hidden />
                History check
              </>
            )}
          </button>
        </TooltipTrigger>
        <TooltipContent
          side="top"
          align="start"
          // Calm surface-token tooltip (not the default dark solid) — matches the CitationPeek treatment.
          className="w-72 max-w-[min(18rem,90vw)] border border-border bg-popover p-3 text-[12px] leading-relaxed text-popover-foreground shadow-md"
        >
          {HISTORY_INTEGRITY_COPY}
        </TooltipContent>
      </Tooltip>

      {!verified && (
        <div className="flex items-start gap-2 pl-0.5">
          <Info className="mt-0.5 size-3 shrink-0 text-warn" aria-hidden />
          <div className="min-w-0 flex-1">
            <p className="text-[12px] leading-relaxed text-ink-soft">
              Something in this brain’s recorded history doesn’t match its seal.
            </p>
            <p className="mt-0.5 text-[11.5px] leading-relaxed text-muted-foreground">
              {integrityReasonLabel(q.data.reason)}
            </p>
          </div>
        </div>
      )}
    </div>
  );
}

/** Compact relative time ("just now", "3h ago", "2d ago") for the activity strip. */
function relativeTime(iso: string): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const secs = Math.max(0, Math.round((Date.now() - then) / 1000));
  if (secs < 60) return "just now";
  const mins = Math.round(secs / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.round(hrs / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

/** The subtle owner opt-in: "let collaborators with write access run maintenance". Owner-only
 *  server-side (403 for a non-owner) — mirrors the auto-write toggle's shape EXACTLY: `checked` is
 *  derived from the brain prop (never one-shot local state, which would desync on unmount/remount for
 *  a gate-weakening flag) and success invalidates the ["brain", id] query so the source of truth
 *  refetches. */
function CurationSharedToggle({ brain }: { brain: Brain }) {
  const qc = useQueryClient();
  const [failed, setFailed] = useState(false);
  const shared = brain.curation_shared ?? false;
  const set = useMutation({
    mutationFn: (enabled: boolean) => setCurationShared(brain.id, enabled),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["brain", brain.id] }); setFailed(false); },
    onError: () => setFailed(true),
  });
  return (
    <div className="mt-1 flex items-center gap-3.5 rounded-[var(--radius)] border border-border bg-card p-3.5">
      <div className="flex-1">
        <div className="text-[13px] font-medium">Let collaborators with write access run maintenance</div>
        <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
          Off by default — only you can run the health check. Turn on to let write-collaborators run
          it too.
        </p>
        {failed && <p className="mt-1 text-xs text-destructive">Couldn’t update. Try again.</p>}
      </div>
      <Switch
        checked={shared}
        disabled={set.isPending}
        aria-label="Let collaborators with write access run maintenance"
        onCheckedChange={(next) => set.mutate(next)}
      />
    </div>
  );
}
