import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, Bot, ChevronDown, Cloud, Download, FileJson, Gauge, HardDrive, Info, Library, Loader2,
  Package, Server, Trash2, Users, Wrench,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@/components/ui/menu";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { ConfirmDangerDialog } from "@/components/ui/ConfirmDangerDialog";
import { LocationBadge, type HostingLocation } from "@/components/patterns/LocationBadge";
import { UsageMeter } from "@/components/patterns/UsageMeter";
import { ProviderModelPicker } from "@/components/models/ProviderModelPicker";
import { ProviderBadge } from "@/components/models/ProviderBadge";
import { ConfirmModelChangeDialog, type ModelChange } from "@/components/models/ConfirmModelChangeDialog";
import { ReembedDialog } from "@/components/models/ReembedDialog";
import { AuthGate } from "@/components/auth/AuthGate";
import { ShareBrain } from "@/components/auth/ShareBrain";
import { ConnectedAppsPanel } from "@/components/auth/ConnectedAppsPanel";
import {
  deleteBrain, downloadBrainOkfZip, downloadBrainZip, exportBrain, getInstanceUsage, setBrainAutoWrite,
  setBrainModelsShared,
} from "@/api/client";
import { downloadBlob, downloadJson } from "@/lib/download";
import { toast } from "@/components/ui/toast";
import {
  getBrainModels, providerOf, putBrainModels, validateProvider, type BrainModels,
} from "@/api/settings";
import { useHostingEdition } from "@/hooks/useHostingEdition";
import type { Brain } from "@/api/types";

const INFERENCE_STAGES = ["describe", "extract", "reconcile", "chat"] as const;

// Honest 3-state hosting copy — only "managed" mentions us / sync. Ported from the design.
const LOCATION_COPY: Record<HostingLocation, string> = {
  local: "This brain lives on your machine — private, and your files on disk are the backup.",
  "self-hosted": "You're running stoa on your own server. You operate it — stoa isn't involved in hosting it.",
  managed: "We host this brain — synced across your devices and backed up for you.",
};
const LOCATION_ICON: Record<HostingLocation, typeof HardDrive> = {
  local: HardDrive,
  "self-hosted": Server,
  managed: Cloud,
};

function mapStages(stages: BrainModels["stages"]): Record<string, string> {
  return Object.fromEntries(Object.entries(stages).map(([k, v]) => [k, v.model]));
}

/** A filesystem-safe filename stem from a brain name (spaces/punctuation → dashes), never empty. */
function slugify(name: string): string {
  return name.trim().toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "") || "brain";
}

function Section({ title, icon: Icon, children }: { title: string; icon: typeof Server; children: React.ReactNode }) {
  return (
    <section className="mt-8 first:mt-0">
      <div className="mb-3 flex items-center gap-2">
        <Icon className="size-4 text-muted-foreground" aria-hidden />
        <h2 className="text-[15px] font-semibold">{title}</h2>
      </div>
      {children}
    </section>
  );
}

/**
 * Per-brain Settings tab (folds the old ⚙ Models tab in). A quiet single column: name/description,
 * where-it-lives (hosting badge — read-only, explicit flag), who-can-access (ShareBrain,
 * auth-gated), models (per-stage picker + re-embed), auto-write + connected apps, maintenance,
 * and a danger zone. Everything here is a reskin over shipped APIs.
 */
export function SettingsTab({ brain }: { brain: Brain }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const edition = useHostingEdition();
  const LocIcon = LOCATION_ICON[edition];

  const autoWrite = brain.auto_write ?? false;
  const [autoWriteConfirmOpen, setAutoWriteConfirmOpen] = useState(false);
  const setAutoWrite = useMutation({
    mutationFn: (enabled: boolean) => setBrainAutoWrite(brain.id, enabled),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["brain", brain.id] });
      setAutoWriteConfirmOpen(false);
    },
  });

  // EXPORT (owner-only) — one sleek "Export" menu-button that hands the user a FILE on THEIR device
  // (never a server-folder write they can't reach). Rendered only for the owner (see the gated
  // Section below).
  const zipName = `${slugify(brain.name)}.zip`;

  // "Everything — .zip": authed fetch of the full portable bundle → download it locally. The
  // control shows a "Preparing…" spinner (disabled) while the server zips; success downloads the
  // file + a subtle toast; failure surfaces a clear inline Alert AND a toast.
  const zipMut = useMutation({
    mutationFn: () => downloadBrainZip(brain.id),
    onSuccess: (blob) => {
      downloadBlob(blob, zipName);
      toast(`Downloaded ${zipName}.`, "ok");
    },
    onError: () => toast("Couldn't prepare your export. Try again.", "danger"),
  });

  // "Just the knowledge graph — JSON-LD (RDF)": the existing standards-RDF path, unchanged. The
  // endpoint RETURNS the JSON-LD document, which we hand to the user as a browser download.
  const jsonLdMut = useMutation({
    mutationFn: () => exportBrain(brain.id, "jsonld"),
    onSuccess: (doc) => {
      downloadJson(`${slugify(brain.name)}.jsonld`, doc);
      toast("Downloaded the knowledge graph as JSON-LD (RDF).", "ok");
    },
    onError: () => toast("Couldn't export as JSON-LD. Try again.", "danger"),
  });

  // "OKF bundle": a strictly OKF-v0.2-conformant, wiki-only archive (concept pages with relative
  // markdown links + provenance frontmatter + index.md/log.md) — Obsidian- & OKF-tool-ready. Same
  // authed-fetch-then-download shape as the .zip path, so it shares the trigger's "Preparing…"
  // spinner + the inline Export-failed Alert below.
  const okfName = `${slugify(brain.name)}-okf.zip`;
  const okfMut = useMutation({
    mutationFn: () => downloadBrainOkfZip(brain.id),
    onSuccess: (blob) => {
      downloadBlob(blob, okfName);
      toast(`Downloaded ${okfName}.`, "ok");
    },
    onError: () => toast("Couldn't prepare your OKF bundle. Try again.", "danger"),
  });

  // DELETE (owner-only, the Danger Zone) — irreversible. Behind a type-the-brain-name confirm. On
  // success we drop the ["brains"] cache (the deleted brain vanishes from the list everywhere) and
  // navigate Home; on failure the dialog stays open with an inline reason (+ a toast), never a stuck
  // spinner. The button/section that opens this is rendered only for the owner (see the gated Section).
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const deleteMut = useMutation({
    mutationFn: () => deleteBrain(brain.id),
    onSuccess: () => {
      setDeleteConfirmOpen(false);
      qc.invalidateQueries({ queryKey: ["brains"] });
      toast(`Deleted “${brain.name}”.`, "ok");
      navigate("/");
    },
    onError: () => {
      toast("Couldn't delete this brain. Try again.", "danger");
    },
  });

  return (
    <div className="mx-auto max-w-[720px] px-5 pb-16 pt-6">
      <div>
        <h1 className="font-display text-[26px]">{brain.name}</h1>
        {brain.description && <p className="mt-1.5 text-sm text-muted-foreground">{brain.description}</p>}
      </div>

      {/* WHERE IT LIVES — the hosting badge (read-only; explicit edition flag, never auto-detected). */}
      <Section title="Where it lives" icon={LocIcon}>
        <div className="edge-highlight flex items-center gap-3.5 rounded-[var(--radius)] border border-border bg-card p-3.5 shadow-sm">
          <LocationBadge location={edition} />
          <p className="flex-1 text-sm leading-relaxed text-ink-soft">{LOCATION_COPY[edition]}</p>
        </div>
      </Section>

      {/* WHO CAN ACCESS — sharing, auth-gated. */}
      <Section title="Who can access" icon={Users}>
        <AuthGate
          fallback={
            <div className="flex items-start gap-3 rounded-[var(--radius)] border border-border bg-card p-3.5">
              <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
              <p className="flex-1 text-sm leading-relaxed text-ink-soft">
                Sharing is available when this instance has auth enabled. Right now stoa is
                single-operator, so this brain is only reachable by you.
              </p>
            </div>
          }
        >
          <div className="rounded-[var(--radius)] border border-border bg-card p-3.5">
            {/* Same per-brain owner signal the Danger Zone / Export gate on (brain.shared === false ⇒
                owner / none-mode / solo). Group add/remove is owner-only server-side; passing this keeps
                the UI in lockstep so a non-owner never sees a control that would only 403. */}
            <ShareBrain brainId={brain.id} isOwner={!brain.shared} />
          </div>
        </AuthGate>
      </Section>

      {/* MODELS — per-stage picker + re-embed, folded from the old Models tab. */}
      <Section title="Models" icon={Server}>
        <ModelsPanel brain={brain} />
        {/* Owner-only opt-in: let write-collaborators change the per-stage models. Sharing-only,
            behind the AuthGate (hidden single-operator) AND hidden when the brain was shared TO me
            (only a brain's owner sets its posture). Byte-identical single-user: auth off → hidden. */}
        {!brain.shared && (
          <AuthGate>
            <ModelsSharedToggle brain={brain} />
          </AuthGate>
        )}
      </Section>

      {/* USAGE — an INSTANCE-LEVEL, TOKEN-based view (questions/documents this period + a
          REAL guiding-$ estimate via the shared price map). A Settings SECTION, not a 6th tab (restraint).
          The engine now records token usage into usage_events, so the shared UsageMeter renders the SAME
          token-precise "guiding estimate" framing the managed account meter uses (no more rough guess).
          The instance /usage endpoint is owner-only + instance-wide, so it 403s for a non-owner; hidden
          under the managed-hosted edition (where the signed-in user isn't the instance owner). Shown for
          every other edition → byte-identical for a self-hoster. */}
      {edition !== "managed" && (
        <Section title="Usage" icon={Gauge}>
          <UsagePanel />
        </Section>
      )}

      {/* AUTO-WRITE (MCP) + connected apps. */}
      <Section title="Auto-write" icon={Bot}>
        <div className="flex items-center gap-3.5 rounded-[var(--radius)] border border-border bg-card p-3.5">
          <div className="flex-1">
            <div className="text-[13.5px] font-semibold">Allow agents to write without review (MCP)</div>
            <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
              Off by default — agents' additions wait for your review. Turn on only for brains you
              want an agent to maintain autonomously.
            </p>
          </div>
          <Switch
            checked={autoWrite}
            disabled={setAutoWrite.isPending}
            aria-label="Allow agents to write without review (MCP)"
            onCheckedChange={(next) => (next ? setAutoWriteConfirmOpen(true) : setAutoWrite.mutate(false))}
          />
        </div>
        {setAutoWrite.isError && (
          <p className="mt-2 text-xs text-destructive">Couldn't update auto-write. Try again.</p>
        )}

        <AuthGate>
          <div className="mt-3 rounded-[var(--radius)] border border-border bg-card p-3.5">
            <ConnectedAppsPanel />
          </div>
        </AuthGate>

        <Dialog open={autoWriteConfirmOpen} onOpenChange={setAutoWriteConfirmOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Turn on auto-write?</DialogTitle>
              <DialogDescription>
                Agents will be able to add to this brain <strong>without your review</strong>. Anything
                they ingest through MCP goes straight into your knowledge graph.
              </DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button variant="ghost" onClick={() => setAutoWriteConfirmOpen(false)}>Cancel</Button>
              <Button disabled={setAutoWrite.isPending} onClick={() => setAutoWrite.mutate(true)}>
                {setAutoWrite.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />}
                Enable auto-write
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </Section>

      {/* EXPORT — owner-only. One sleek "Export" menu-button that always hands the user a FILE on
          THEIR device (everywhere — local + hosted): "Everything — .zip" (the full portable bundle)
          or the knowledge graph as JSON-LD (RDF). Gated on the SAME owner signal the tab's other
          owner-only affordances use (brain.shared === false ⇒ owner / none-mode / solo) — hidden for
          a brain shared TO me. */}
      {!brain.shared && (
        <Section title="Export" icon={Package}>
          <div className="edge-highlight rounded-[var(--radius)] border border-border bg-card p-3.5">
            <p className="text-sm leading-relaxed text-ink-soft">
              Download everything in this brain — your files, notes, wiki pages, and knowledge graph —
              as a single archive. It's yours; take it anywhere.
            </p>

            <div className="mt-3.5">
              <Menu>
                <MenuTrigger asChild>
                  <Button
                    variant="secondary"
                    disabled={zipMut.isPending || okfMut.isPending}
                    className="group max-sm:w-full"
                  >
                    {zipMut.isPending || okfMut.isPending ? (
                      <>
                        <Loader2 className="size-4 animate-spin" aria-hidden />
                        Preparing…
                      </>
                    ) : (
                      <>
                        <Download className="size-4" aria-hidden />
                        Export
                        <ChevronDown
                          className="size-3.5 opacity-60 transition-transform duration-200 group-data-[state=open]:rotate-180"
                          aria-hidden
                        />
                      </>
                    )}
                  </Button>
                </MenuTrigger>
                <MenuContent align="start" sideOffset={8} className="w-[320px]">
                  {/* Primary, emphasized: the whole brain as one downloadable archive. */}
                  <MenuItem onSelect={() => zipMut.mutate()} className="items-start">
                    <span
                      className="mt-0.5 grid size-9 shrink-0 place-items-center rounded-[10px] bg-accent-soft text-primary"
                      aria-hidden
                    >
                      <Package className="size-4" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-baseline gap-1.5">
                        <span className="text-[13.5px] font-semibold">Everything</span>
                        <span className="font-mono text-[11px] text-muted-foreground">— .zip</span>
                      </span>
                      <span className="mt-0.5 block text-[11.5px] leading-snug text-muted-foreground">
                        Files, notes, wiki pages, and the knowledge graph — one archive.
                      </span>
                    </span>
                  </MenuItem>

                  <div className="mx-1 my-1 h-px bg-line" aria-hidden />

                  {/* Secondary: the standards-RDF slice of just the graph. */}
                  <MenuItem onSelect={() => jsonLdMut.mutate()} className="items-start">
                    <span
                      className="mt-0.5 grid size-9 shrink-0 place-items-center rounded-[10px] bg-surface-hover text-ink-soft"
                      aria-hidden
                    >
                      <FileJson className="size-4" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block text-[13.5px] font-medium">Just the knowledge graph</span>
                      <span className="mt-0.5 block text-[11.5px] leading-snug text-muted-foreground">
                        JSON-LD (RDF) — a single standards document.
                      </span>
                    </span>
                  </MenuItem>

                  {/* Tertiary: a strictly OKF-v0.2-conformant, portable wiki — Obsidian & OKF-tool ready. */}
                  <MenuItem onSelect={() => okfMut.mutate()} className="items-start">
                    <span
                      className="mt-0.5 grid size-9 shrink-0 place-items-center rounded-[10px] bg-surface-hover text-ink-soft"
                      aria-hidden
                    >
                      <Library className="size-4" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block text-[13.5px] font-medium">Open Knowledge Format (OKF) bundle</span>
                      <span className="mt-0.5 block text-[11.5px] leading-snug text-muted-foreground">
                        An open, portable knowledge bundle — opens in Obsidian and any Markdown editor.
                      </span>
                    </span>
                  </MenuItem>
                </MenuContent>
              </Menu>
            </div>

            {(zipMut.isError || jsonLdMut.isError || okfMut.isError) && (
              <Alert variant="destructive" className="mt-3.5">
                <AlertTriangle aria-hidden />
                <AlertTitle>Export failed</AlertTitle>
                <AlertDescription>
                  {zipMut.isError
                    ? "Couldn't prepare your .zip download. Try again."
                    : okfMut.isError
                      ? "Couldn't prepare your OKF bundle. Try again."
                      : "Couldn't export the knowledge graph as JSON-LD. Try again."}
                </AlertDescription>
              </Alert>
            )}
          </div>
        </Section>
      )}

      {/* Maintenance moved OUT of Settings to its own first-class "Health" brain tab —
          keeping a brain healthy is a recurring activity, not a setting. See BrainWorkspace + BrainTabStrip. */}

      {/* DANGER ZONE — owner-only, always LAST (GitHub-style). Gated on the SAME owner signal as Export
          (brain.shared === false ⇒ owner / none-mode / solo) so a shared/non-owner user never sees it;
          the backend DELETE /brains/{id} is owner-only too (non-owner → 404) — this is the graceful
          front door AND a second fence. Deleting is irreversible + wipes everything derived from the
          brain, so it's behind a type-the-brain-name confirm (the app's first type-to-confirm). */}
      {!brain.shared && (
        <Section title="Danger zone" icon={AlertTriangle}>
          <div className="flex flex-col gap-3 rounded-[var(--radius)] border border-destructive/40 bg-destructive-soft p-3.5 sm:flex-row sm:items-center">
            <div className="flex-1">
              <div className="text-[13.5px] font-semibold text-destructive">Delete this brain</div>
              <p className="mt-0.5 text-xs leading-relaxed text-ink-soft">
                Permanently removes this brain and everything derived from it — all sources, the
                knowledge graph, every embedding, and all stored files. This can't be undone. Consider
                exporting it first.
              </p>
            </div>
            <div className="shrink-0 sm:self-center">
              <Button
                variant="destructive"
                className="max-sm:w-full"
                onClick={() => setDeleteConfirmOpen(true)}
              >
                <Trash2 className="size-4" aria-hidden /> Delete brain
              </Button>
            </div>
          </div>

          <ConfirmDangerDialog
            open={deleteConfirmOpen}
            onOpenChange={setDeleteConfirmOpen}
            title="Delete this brain?"
            confirmPhrase={brain.name}
            confirmLabel="Delete brain"
            pending={deleteMut.isPending}
            error={deleteMut.isError ? "Couldn't delete this brain. Try again." : null}
            onConfirm={() => deleteMut.mutate()}
          >
            <p>
              This permanently deletes{" "}
              <strong className="text-foreground">{brain.name}</strong> and everything derived from
              it — all sources, the knowledge graph, every embedding, and all stored files. This
              cannot be undone.
            </p>
            <p>To confirm, type the brain's name below.</p>
          </ConfirmDangerDialog>
        </Section>
      )}
    </div>
  );
}

/** The self-host Usage section: loads the INSTANCE-LEVEL, TOKEN-based usage view and
 *  renders the shared UsageMeter in the SOLID "guiding estimate" framing (the engine now records token
 *  usage into usage_events, so the $ is a real token-based estimate via the shared price map — no longer
 *  a hedged count-derived guess). Fail-soft — a load error shows a quiet line, never a broken tab. */
function UsagePanel() {
  const { data, isLoading, isError } = useQuery({
    queryKey: ["instance-usage"],
    queryFn: () => getInstanceUsage(),
  });

  if (isLoading) {
    return <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden />;
  }
  if (isError || !data) {
    return (
      <p className="text-sm text-muted-foreground">
        Couldn't load usage right now. Try again shortly.
      </p>
    );
  }
  return (
    <UsageMeter
      questions={data.questions}
      documents={data.documents}
      periodLabel="This month"
      estimateUsdLow={data.estimate_usd_low}
      estimateUsdHigh={data.estimate_usd_high}
      estimateLabel={data.estimate_label}
    />
  );
}

/** The per-stage model picker + re-embed box — lifted from the old BrainWorkspace ⚙ Models tab so
 *  the shipped mix-and-match flow (draft → confirm → apply, gated on a provider check) is preserved. */
function ModelsPanel({ brain }: { brain: Brain }) {
  const qc = useQueryClient();
  const [customize, setCustomize] = useState(false);
  const [draftModels, setDraftModels] = useState<Record<string, string>>({});
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [embedTarget, setEmbedTarget] = useState("");
  const [reembedOpen, setReembedOpen] = useState(false);

  const { data: bm } = useQuery({
    queryKey: ["brain-models", brain.id],
    queryFn: () => getBrainModels(brain.id),
  });

  const setStage = useMutation({
    mutationFn: (overrides: Record<string, string>) => putBrainModels(brain.id, overrides),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["brain-models", brain.id] });
      setDraftModels({});
    },
  });

  if (!bm) {
    return <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden />;
  }

  const savedStages = mapStages(bm.stages);
  const derivedModels: Record<string, string> = {
    ...savedStages,
    embed: bm.embedder.model,
    reranker: bm.reranker.model,
    ...draftModels,
  };
  const changes: ModelChange[] = INFERENCE_STAGES.flatMap((stage) => {
    const to = derivedModels[stage];
    const from = savedStages[stage] ?? "";
    return to && to !== from
      ? [{ stage, from: from.split("/").pop() || "—", to: to.split("/").pop() || to }]
      : [];
  });
  const overrides: Record<string, string> = {};
  for (const c of changes) overrides[c.stage] = derivedModels[c.stage];
  const rerankFrom = bm.reranker.model;
  const rerankTo = derivedModels.reranker;
  if (rerankTo !== rerankFrom) {
    overrides.reranker = rerankTo;
    changes.push({
      stage: "reranker",
      from: rerankFrom ? rerankFrom.split("/").pop() || rerankFrom : "None (off)",
      to: rerankTo ? rerankTo.split("/").pop() || rerankTo : "None (off)",
    });
  }
  const hasDraft = Object.keys(draftModels).length > 0;
  const chatModel = derivedModels.chat || savedStages.chat || "";
  // Sharee gating: a non-owner sharee may edit the per-stage models ONLY when the owner shared
  // model control (models_shared). An owner / solo / none-mode user (brain.shared false/absent) always
  // can → byte-identical single-user. A blocked sharee sees the read-only summary + a calm hint, never
  // an error; the server also enforces this (owner-only gate), so this is the graceful UX mirror.
  const canEdit = !brain.shared || (brain.models_shared ?? false);

  return (
    <div className="space-y-4">
      {/* "Which model does what" — the SIX stages, always shown so no stage feels like it doesn't
          run: describe / extract / reconcile / chat + embedder (pinned) + reranker
          (auto). Reads as the saved summary; the full per-stage picker is behind Customize. */}
      <div className="rounded-[var(--radius)] border border-border bg-card p-4" data-testid="models-saved-summary">
        <div className="mb-3 flex items-center justify-between">
          <span className="key-label">Which model does what</span>
          {/* "Customize" is a real affordance, not a faint ghost: an outlined button with a
              wrench icon so it stands out tastefully (no loud color). Disabled for a blocked
              sharee (the owner hasn't shared model control). */}
          <Button variant="outline" size="sm" disabled={!canEdit}
                  onClick={() => setCustomize((c) => !c)}>
            {customize ? "Hide" : <><Wrench className="size-3.5" aria-hidden /> Customize</>}
          </Button>
        </div>
        <div className="space-y-1.5">
          {Object.entries(bm.stages).map(([stage, info]) => (
            <SummaryRow key={stage} stage={stage} provider={info.provider} model={info.model} />
          ))}
          <SummaryRow
            stage="embedder" provider={bm.embedder.provider} model={bm.embedder.model}
            note="pinned · rebuilds index"
          />
          <SummaryRow
            stage="reranker" provider={bm.reranker.provider} model={bm.reranker.model}
            fallback="Auto · adaptive"
          />
        </div>
        {!canEdit ? (
          /* A blocked non-owner sharee: the owner hasn't shared model control. A calm,
             read-only hint (never an error), mirroring the maintenance panel's "managed by the owner"
             posture. The server enforces this too (owner-only gate). */
          <p className="mt-3 flex items-start gap-2 border-t border-border/60 pt-3 text-[12.5px] leading-relaxed text-ink-soft">
            <Info className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <span>
              These models are managed by the brain's <b className="text-foreground">owner</b>. You can
              see what runs at each stage, but only the owner can change it for this shared brain.
            </span>
          </p>
        ) : !customize && (
          <p className="mt-3 flex items-start gap-2 border-t border-border/60 pt-3 text-[12.5px] leading-relaxed text-ink-soft">
            <Server className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            {/* The per-stage rows above already name the exact provider + model stoa chose for
                each stage (its strong default), so the explainer points at that rather than claiming
                a specific provider generically. stoa deliberately routes cheap/fast work (describe) to
                a smaller model and the heavy reasoning (extract/reconcile/chat) to a stronger one. */}
            <span>
              <b className="text-foreground">Auto (recommended).</b> The rows above show the exact model
              stoa picked for each stage — a fast, cheap model for reading, a strong reasoner for
              extraction, reconciliation, and chat. You don't have to choose. Hit <b>Customize</b> only
              to mix providers or models per stage.
            </span>
          </p>
        )}
      </div>

      {customize && (
        <>
          <ProviderModelPicker
            scope="brain"
            models={derivedModels}
            onChange={(patch) => setDraftModels(patch.models)}
          />
          <p className="text-[11.5px] text-muted-foreground">
            Only models from a <b>verified</b> provider are selectable.
          </p>

          <div className="flex justify-end">
            <Button disabled={!hasDraft || setStage.isPending} onClick={() => setConfirmOpen(true)}>
              {setStage.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />} Save
            </Button>
          </div>
          {setStage.isError && <p className="text-xs text-destructive">Couldn't save model changes. Try again.</p>}
        </>
      )}

      <ConfirmModelChangeDialog
        open={confirmOpen}
        changes={changes}
        embedderWarning={false}
        validate={() => validateProvider({ provider: providerOf(chatModel), model: chatModel, mode: "chat" })}
        onOpenChange={setConfirmOpen}
        onConfirm={() => {
          setConfirmOpen(false);
          setStage.mutate(overrides);
        }}
      />

      {customize && (
        <div className="space-y-2 rounded-[var(--radius)] border border-border bg-card p-4">
          <div className="key-label">Embedder</div>
          <p className="text-xs text-muted-foreground">
            Changing the embedder rebuilds the whole index — run a Re-embed.
          </p>
          <div className="flex items-center gap-2">
            <Input
              value={embedTarget}
              aria-label="New embedder model"
              onChange={(e) => setEmbedTarget(e.target.value)}
              placeholder={bm.embedder.model || "e.g. bedrock/titan-embed-text-v2"}
              className="h-8 text-xs"
            />
            <Button variant="secondary" size="sm" disabled={setStage.isPending} onClick={() => setReembedOpen(true)}>
              Re-embed…
            </Button>
          </div>
        </div>
      )}

      <ReembedDialog
        open={reembedOpen}
        brain={{ id: brain.id, name: brain.name }}
        targetModel={embedTarget || bm.embedder.model}
        onOpenChange={setReembedOpen}
      />
    </div>
  );
}

/** The subtle owner opt-in: "let write-collaborators change the per-stage models". Owner-only
 *  server-side (403 for a non-owner) — mirrors CurationSharedToggle's shape EXACTLY: `checked` derives
 *  from the brain prop (never one-shot local state, which would desync on remount for a gate-weakening
 *  flag) and success invalidates the ["brain", id] query so the source of truth refetches. */
function ModelsSharedToggle({ brain }: { brain: Brain }) {
  const qc = useQueryClient();
  const [failed, setFailed] = useState(false);
  const shared = brain.models_shared ?? false;
  const set = useMutation({
    mutationFn: (enabled: boolean) => setBrainModelsShared(brain.id, enabled),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["brain", brain.id] }); setFailed(false); },
    onError: () => setFailed(true),
  });
  return (
    <div className="mt-3 flex items-center gap-3.5 rounded-[var(--radius)] border border-border bg-card p-3.5">
      <div className="flex-1">
        <div className="text-[13px] font-medium">Let collaborators with write access change the models</div>
        <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
          Off by default — only you can change this brain's per-stage models. Turn on to let
          write-collaborators change them too.
        </p>
        {failed && <p className="mt-1 text-xs text-destructive">Couldn’t update. Try again.</p>}
      </div>
      <Switch
        checked={shared}
        disabled={set.isPending}
        aria-label="Let collaborators with write access change the models"
        onCheckedChange={(next) => set.mutate(next)}
      />
    </div>
  );
}

/** One row in the "which model does what" summary: the stage name, a provider badge (when set), and
 *  the model id (or a fallback like "Auto · adaptive" for an off reranker). Optional note for pins. */
function SummaryRow({
  stage, provider, model, note, fallback = "None (off)",
}: {
  stage: string; provider: string; model: string; note?: string; fallback?: string;
}) {
  return (
    // Mobile (max-sm): stack so the (often long, un-truncatable) model id gets its own full-width
    // line instead of squeezing the stage/note cluster off-screen. min-w-0 + truncate on the id
    // cluster is the pathological-id guard. Desktop (>=sm) is byte-identical — every mobile behavior
    // is max-sm:-gated and min-w-0/truncate are inert when there's room.
    <div className="flex items-center justify-between text-sm max-sm:flex-col max-sm:items-start max-sm:gap-0.5">
      <span className="flex items-center gap-2">
        <span className="capitalize">{stage}</span>
        {note && <span className="rounded bg-warn-soft px-1.5 py-0.5 text-[10px] text-ink-soft">{note}</span>}
      </span>
      <span className="flex min-w-0 items-center gap-2 max-sm:w-full">
        {model ? <ProviderBadge provider={provider} /> : null}
        <span className="truncate font-mono text-xs text-foreground">
          {model ? model.split("/").pop() : fallback}
        </span>
      </span>
    </div>
  );
}
