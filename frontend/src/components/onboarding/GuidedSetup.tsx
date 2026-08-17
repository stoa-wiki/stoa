import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import {
  ArrowLeft, ArrowRight, Check, Cloud, Cpu, DoorOpen, FileText, Gem, KeyRound, ListChecks, Loader2,
  MessageSquare, Server, Sparkles, Upload, X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Mark } from "@/components/patterns/Wordmark";
import { ProvidersRegistry } from "@/components/models/ProvidersRegistry";
import { createBrain, listBrains } from "@/api/client";
import { getSettings, putSettings, type SettingsUpdate } from "@/api/settings";
import { useProviderConfig } from "@/hooks/useProviderConfig";
import { useBrainState } from "@/state/BrainContext";

/**
 * The guided first-run walkthrough, reworked to the DESIGN'S DEPTH + BEHAVIOR. A skippable
 * walkthrough rendered as a pure OVERLAY — it never navigates the underlying screen. Key behaviors:
 *   • "Create a brain" and "Add a document" are now TWO distinct steps, each SKIPPABLE — a
 *     skipped step is shown CHECKED (visual pleasantness), never blocked.
 *   • The "Add a document" step is a REAL in-place file picker — the same gesture as the
 *     composer "+": a hidden <input type=file> that stages the picked files for the Ingest tab. No
 *     more static design stand-in that did nothing.
 *   • The right panel scrolls cleanly and no longer clips its content — a bounded flex column
 *     with a `min-h-0` scroll region.
 *   • Re-opening from Settings ALWAYS starts at step 1 — a reset fires on the open transition.
 * Also: AUTO-DETECT a configured provider (the REAL `GET /settings` signal), the
 * in-wizard real provider setup (embedded ProvidersRegistry), the "how stoa picks models" explainer,
 * and never surfacing the `fake` test stub.
 */
const STEPS = [
  { id: "model", title: "Connect a model", icon: Server, blurb: "stoa needs a model to read and reason. Connect one below — you only do this once." },
  { id: "brain", title: "Create a brain", icon: Sparkles, blurb: "A brain is a focused knowledge base — one per area of your life or work. Name your first one, or skip and do it later." },
  { id: "document", title: "Add a document", icon: Upload, blurb: "Drop in something you know well — a PDF, a transcript, an email thread. stoa reads it for you. You can always add more later." },
  { id: "review", title: "Review what stoa found", icon: ListChecks, blurb: "See the entities and claims it extracted before anything is saved. This is the moment stoa becomes more than upload-and-index." },
  { id: "interact", title: "Ask a question", icon: MessageSquare, blurb: "Get a cited answer and click straight through to the exact source passage — and see how it was found." },
] as const;

export function GuidedSetup({
  open,
  onClose,
  onFinish,
}: {
  open: boolean;
  onClose: () => void; // skip / dismiss (still records completion — never re-annoy)
  onFinish: () => void; // finished the walkthrough
}) {
  const navigate = useNavigate();
  const { setActiveBrainId, stagePendingFiles } = useBrainState();
  const [step, setStep] = useState(0);
  const [done, setDone] = useState<Set<number>>(new Set());
  // Files picked in the "Add a document" step, staged on finish for the Ingest tab to drain.
  const [pickedFiles, setPickedFiles] = useState<File[]>([]);

  // REAL auto-detect: is a provider already configured (Settings or env)? The `fake` stub never counts.
  const providerCfg = useProviderConfig(open);
  const modelReady = providerCfg.anyConfigured;

  // The brain we anchor the guided actions to: an existing brain, or one created in-wizard.
  const { data: brains = [] } = useQuery({ queryKey: ["brains"], queryFn: listBrains, enabled: open });
  const [createdBrainId, setCreatedBrainId] = useState<string | null>(null);
  const targetBrainId = createdBrainId ?? brains[0]?.id ?? null;

  // AUTO-PROGRESS on completion: when the user finishes a step's real action, advance
  // to the next step without a "Continue" click. Edge-triggered (only on the actual completion
  // transition, while the user is ON that step) so it never yanks the user forward or fires on the
  // pre-configured/first-load state. `armedRef` gates the model auto-advance until the provider
  // signal has SETTLED once — so an already-configured instance (modelReady true from load) records
  // a `true` baseline and does NOT auto-skip step 0; only a genuine "just became configured" (the
  // user set a provider in-wizard) advances.
  const armedRef = useRef(false);
  const prevReadyRef = useRef(false);

  // Always resume at STEP 1 (the FIRST step) when the wizard is (re)opened, e.g. from Settings.
  // Reset on the closed→open transition so a returning user never lands mid-way.
  const wasOpen = useRef(open);
  useEffect(() => {
    if (open && !wasOpen.current) {
      setStep(0);
      setDone(new Set());
      setCreatedBrainId(null);
      setPickedFiles([]);
      armedRef.current = false;   // re-baseline the model auto-advance on each fresh open
      prevReadyRef.current = false;
    }
    wasOpen.current = open;
  }, [open]);

  // Step 0 auto-completes the instant a real provider is detected (mirrors the design pre-marking
  // it done "at sign-in") AND, if the user JUST connected one while on the model step, auto-advances
  // to step 1. Honest: only when the real provider signal says so.
  useEffect(() => {
    if (providerCfg.isLoading) return;              // wait for the real signal to settle
    if (modelReady) setDone((d) => (d.has(0) ? d : new Set(d).add(0)));
    if (!armedRef.current) {                        // first settle → record baseline, don't advance
      armedRef.current = true;
      prevReadyRef.current = modelReady;
      return;
    }
    // A genuine false→true transition while on the model step → advance to "Create a brain".
    if (modelReady && !prevReadyRef.current && step === 0) setStep(1);
    prevReadyRef.current = modelReady;
  }, [providerCfg.isLoading, modelReady, step]);

  const pct = Math.round((done.size / STEPS.length) * 100);
  const complete = (i: number) => setDone((d) => new Set(d).add(i));
  const next = () => {
    complete(step);
    if (step < STEPS.length - 1) setStep(step + 1);
    else finishAndGo();
  };
  // A step the user chooses not to do now is marked CHECKED (visual pleasantness), then we
  // advance. Distinct from "Skip" (dismiss the whole wizard) in the top-right.
  const skipStep = () => next();

  // Finishing: if the user picked files, stage them + land on the brain's Ingest tab (its
  // denoise/review flow drains them). Else hop to Interact if a brain exists. Else just close.
  const finishAndGo = () => {
    if (targetBrainId) {
      setActiveBrainId(targetBrainId);
      if (pickedFiles.length > 0) {
        stagePendingFiles(pickedFiles);
        navigate(`/brains/${targetBrainId}?tab=ingest`);
      } else {
        navigate(`/brains/${targetBrainId}?tab=interact`);
      }
    }
    onFinish();
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent
        showCloseButton={false}
        // NB: override the base dialog's `sm:max-w-lg` (512px) — without `max-w-[940px]` the wizard
        // is capped to 512px and the right panel feels cramped/clips.
        className="grid h-[min(88vh,680px)] w-[min(940px,100%)] max-w-[940px] grid-cols-1 grid-rows-[auto_1fr] gap-0 overflow-hidden p-0 sm:max-w-[940px] md:grid-cols-[300px_1fr] md:grid-rows-1"
      >
        <DialogTitle className="sr-only">Get your first cited answer</DialogTitle>

        {/* Left rail — progress + step list (all steps freely clickable). Scrolls on its own if the
            list ever exceeds the panel, so it can never clip the right side's layout. */}
        <div className="overflow-y-auto border-b border-border bg-secondary p-6 md:border-b-0 md:border-r">
          <Mark size={22} />
          <div className="mt-5 font-display text-[21px] leading-tight tracking-[-0.02em]">
            Get your first<br />cited answer.
          </div>
          <p className="mt-2 text-[13px] text-ink-soft">A few steps, about two minutes — on your own document.</p>

          <div className="mb-4 mt-4.5">
            <div className="h-[5px] overflow-hidden rounded-full bg-card">
              <motion.div animate={{ width: `${pct}%` }} className="h-full bg-primary" />
            </div>
            <div className="mt-1.5 text-[11.5px] text-muted-foreground">{done.size} of {STEPS.length} done</div>
          </div>

          <div className="flex flex-col gap-0.5">
            {STEPS.map((st, i) => {
              const isDone = done.has(i);
              const active = i === step;
              const Icon = st.icon;
              return (
                <button
                  key={st.id}
                  data-testid={`step-${i}`}
                  data-done={isDone}
                  onClick={() => setStep(i)}
                  className={
                    "flex items-center gap-2.5 rounded-[10px] px-2.5 py-2 text-left transition-colors " +
                    (active ? "bg-card" : "hover:bg-surface-hover")
                  }
                >
                  <span
                    className={
                      "flex size-[25px] shrink-0 items-center justify-center rounded-full " +
                      (isDone
                        ? "bg-secondary-brand text-white"
                        : active
                          ? "bg-primary-soft text-primary"
                          : "bg-card text-muted-foreground")
                    }
                  >
                    {isDone ? <Check className="size-3.5" aria-hidden /> : <Icon className="size-3.5" aria-hidden />}
                  </span>
                  <span className="min-w-0">
                    <span
                      className={
                        "block text-[13px] " +
                        (active || isDone ? "font-semibold text-foreground" : "font-medium text-muted-foreground")
                      }
                    >
                      {st.title}
                    </span>
                    {i === 0 && isDone && <span className="text-[10.5px] text-muted-foreground">already connected</span>}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Right panel — the current step. A bounded flex column: a fixed Skip row, a min-h-0
            scroll region (never clips), and a fixed footer. */}
        <div className="flex min-h-0 flex-col overflow-hidden p-7">
          <div className="flex shrink-0 justify-end">
            <Button variant="ghost" size="sm" onClick={onClose}>
              Skip <X className="size-3.5" aria-hidden />
            </Button>
          </div>
          <AnimatePresence mode="wait">
            <motion.div
              key={step}
              initial={{ opacity: 0, x: 12 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -12 }}
              transition={{ duration: 0.18 }}
              className="min-h-0 flex-1 overflow-y-auto pr-1"
            >
              <StepBody
                step={step}
                modelReady={modelReady}
                configured={providerCfg.configured}
                hasBrain={!!targetBrainId}
                // Creating a brain auto-advances to "Add a document" (no Continue click). Guard
                // on `step === 1` so a brain created via a different surface can't yank the user.
                onBrainCreated={(id) => {
                  setCreatedBrainId(id);
                  complete(1);
                  if (step === 1) setStep(2);
                }}
                pickedFiles={pickedFiles}
                onFilesPicked={(files) => { setPickedFiles(files); complete(2); }}
                onClearFiles={() => setPickedFiles([])}
              />
            </motion.div>
          </AnimatePresence>
          <div className="mt-5 flex shrink-0 items-center justify-between border-t border-border pt-4">
            <Button variant="ghost" disabled={step === 0} onClick={() => setStep(step - 1)}>
              <ArrowLeft className="size-4" aria-hidden /> Back
            </Button>
            <div className="flex items-center gap-2">
              {/* The brain + document steps are skippable (marked checked, not blocked). */}
              {(step === 1 || step === 2) && (
                <Button variant="ghost" onClick={skipStep}>
                  Skip for now
                </Button>
              )}
              {/* The final step gets a warmer, more inviting close than a plain "Finish": you're
                  stepping INTO your stoa (the ancient covered walkway the product is named for).
                  Earlier steps keep the neutral "Continue". */}
              {step === STEPS.length - 1 ? (
                <Button onClick={next}>
                  <DoorOpen className="size-4" aria-hidden /> Enter your stoa
                </Button>
              ) : (
                <Button onClick={next}>
                  Continue <ArrowRight className="size-4" aria-hidden />
                </Button>
              )}
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function StepBody({
  step, modelReady, configured, hasBrain, onBrainCreated, pickedFiles, onFilesPicked, onClearFiles,
}: {
  step: number;
  modelReady: boolean;
  configured: string[];
  hasBrain: boolean;
  onBrainCreated: (id: string) => void;
  pickedFiles: File[];
  onFilesPicked: (files: File[]) => void;
  onClearFiles: () => void;
}) {
  const st = STEPS[step];
  const Icon = st.icon;

  return (
    <div>
      <div className="mb-3.5 flex size-[46px] items-center justify-center rounded-[13px] bg-primary-soft text-primary">
        <Icon className="size-[23px]" aria-hidden />
      </div>
      <h2 className="font-display text-[22px]">{st.title}</h2>
      <p className="mt-1.5 text-[14px] leading-[1.6] text-ink-soft">{st.blurb}</p>

      {step === 0 && <ModelStep modelReady={modelReady} configured={configured} />}
      {step === 1 && <BrainStep hasBrain={hasBrain} onBrainCreated={onBrainCreated} />}
      {step === 2 && <DocumentStep pickedFiles={pickedFiles} onFilesPicked={onFilesPicked} onClearFiles={onClearFiles} />}
      {step === 3 && <ReviewStep />}
      {step === 4 && <InteractStep />}
    </div>
  );
}

// Friendly labels for the auto-detect "connected" confirmation. Only REAL providers appear.
const PROVIDER_LABEL: Record<string, string> = {
  anthropic: "Anthropic", bedrock: "Amazon Bedrock", openai: "OpenAI", google: "Google", ollama: "Ollama",
};

/** Step 0 — connect a model. If auto-detect found a real provider, show a "connected" confirmation
 *  + the how-stoa-picks-models explainer. Otherwise embed the REAL ProvidersRegistry so the user
 *  configures a real provider IN the wizard (the wizard never closes). Never mentions `fake`. */
function ModelStep({ modelReady, configured }: { modelReady: boolean; configured: string[] }) {
  const qc = useQueryClient();
  const { data: settings } = useQuery({ queryKey: ["settings"], queryFn: getSettings });
  const [draft, setDraft] = useState<SettingsUpdate>({});

  // Persist any creds the user enters in the embedded registry (so a Verify + Save actually sticks).
  const save = useMutation({
    mutationFn: () => putSettings(draft),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["settings"] });
      qc.invalidateQueries({ queryKey: ["catalog"] });
      setDraft({});
    },
  });

  if (modelReady) {
    return (
      <div className="mt-4 space-y-3">
        <div className="flex items-center gap-3 rounded-[var(--radius)] border border-secondary-brand/40 bg-secondary-brand-soft p-3.5">
          <span className="grid size-9 place-items-center rounded-full bg-secondary-brand text-white">
            <Check className="size-4.5" aria-hidden />
          </span>
          <div>
            <div className="text-sm font-semibold">You're connected.</div>
            <div className="text-xs text-ink-soft">
              {configured.map((p) => PROVIDER_LABEL[p] ?? p).join(" · ")} · change or add providers anytime in Settings.
            </div>
          </div>
        </div>
        <HowStoaPicksModels />
      </div>
    );
  }

  return (
    <div className="mt-4 space-y-3">
      {/* A quick, glanceable provider-card grid (the design's step-0 depth), then the real setup. */}
      <div className="grid grid-cols-2 gap-2.5">
        {[
          { name: "Anthropic", d: "Claude models", Icon: Sparkles },
          { name: "Amazon Bedrock", d: "Via your AWS account", Icon: Cloud },
          { name: "OpenAI", d: "GPT + embeddings", Icon: KeyRound },
          { name: "Google", d: "Gemini models", Icon: Gem },
          { name: "Ollama", d: "Fully local & offline", Icon: Cpu },
        ].map((p) => (
          <div key={p.name} className="rounded-[var(--radius)] border border-border bg-card p-3">
            <p.Icon className="size-4 text-muted-foreground" aria-hidden />
            <div className="mt-2 text-[13.5px] font-semibold">{p.name}</div>
            <div className="text-[11.5px] text-muted-foreground">{p.d}</div>
          </div>
        ))}
      </div>

      <div className="rounded-[var(--radius)] border border-border bg-card p-3">
        <div className="key-label mb-2">Set one up now</div>
        {settings ? (
          <ProvidersRegistry
            settings={settings}
            region={draft.aws_region}
            baseUrl={draft.ollama_base_url}
            onCredsChange={(patch) => setDraft((d) => ({ ...d, ...patch }))}
          />
        ) : (
          <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden />
        )}
        {Object.keys(draft).length > 0 && (
          <div className="mt-3 flex justify-end">
            <Button size="sm" disabled={save.isPending} onClick={() => save.mutate()}>
              {save.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />} Save provider
            </Button>
          </div>
        )}
      </div>

      <HowStoaPicksModels />
    </div>
  );
}

/** The "how stoa picks models" explainer — the Auto-recommended framing (mirrors Settings copy). */
function HowStoaPicksModels() {
  return (
    <div className="flex items-start gap-2.5 rounded-[var(--radius)] border border-border bg-card p-3.5">
      <Server className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
      <p className="text-[13px] leading-relaxed">
        <b>Auto (recommended).</b>{" "}
        <span className="text-ink-soft">
          stoa picks a strong default for reading, extraction, reconciliation, chat, and search — you
          don't have to choose. Open <b>Customize</b> in Settings only if you want to mix providers per
          stage.
        </span>
      </p>
    </div>
  );
}

/** Step 1 — create a brain. Brain-create happens IN the wizard (no navigation away). Skippable
 *  (the footer's "Skip for now" marks it checked). */
function BrainStep({ hasBrain, onBrainCreated }: { hasBrain: boolean; onBrainCreated: (id: string) => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: () => createBrain(name.trim(), ""),
    onSuccess: (brain) => {
      qc.invalidateQueries({ queryKey: ["brains"] });
      onBrainCreated(brain.id);
      setName("");
    },
  });

  return (
    <div className="mt-4 space-y-3">
      {!hasBrain ? (
        <div className="rounded-[var(--radius)] border border-border bg-card p-3.5">
          <div className="key-label mb-2">Name your brain</div>
          <p className="mb-2 text-[12.5px] text-muted-foreground">
            e.g. <span className="text-ink-soft">Product &amp; Strategy</span>. Creating it here keeps you in the walkthrough.
          </p>
          <div className="flex gap-2">
            <Input
              aria-label="Brain name"
              value={name}
              placeholder="Name your first brain"
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && name.trim()) create.mutate(); }}
            />
            <Button disabled={!name.trim() || create.isPending} onClick={() => create.mutate()}>
              {create.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />} Create
            </Button>
          </div>
          {create.isError && <p className="mt-2 text-xs text-destructive">Couldn't create the brain. Try again.</p>}
        </div>
      ) : (
        <div className="flex items-center gap-2.5 rounded-[var(--radius)] border border-secondary-brand/40 bg-secondary-brand-soft p-3">
          <Check className="size-4 text-secondary-brand" aria-hidden />
          <span className="text-[13px]">Your brain is ready — add a document to it next.</span>
        </div>
      )}
    </div>
  );
}

/** Step 2 — add a document. A REAL in-place file picker: the drop-zone click-opens a hidden
 *  <input type=file multiple> (the same gesture as the composer "+"). Picked files are staged for
 *  the Ingest tab on finish. Skippable (marked checked). */
function DocumentStep({
  pickedFiles, onFilesPicked, onClearFiles,
}: {
  pickedFiles: File[];
  onFilesPicked: (files: File[]) => void;
  onClearFiles: () => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const take = (list: FileList | null | undefined) => {
    const files = Array.from(list ?? []);
    if (files.length) onFilesPicked(files);
  };

  return (
    <div className="mt-4 space-y-3">
      {/* The REAL drop-zone: drag-and-drop OR click to open the OS file picker. */}
      <div
        role="button"
        tabIndex={0}
        aria-label="Add a document by dropping or browsing"
        onClick={() => inputRef.current?.click()}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); inputRef.current?.click(); } }}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); take(e.dataTransfer?.files); }}
        className={
          "cursor-pointer rounded-[14px] border-[1.5px] border-dashed px-5 py-7 text-center transition-colors focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 " +
          (drag ? "border-primary bg-primary-soft" : "border-line-strong bg-secondary hover:border-primary/40")
        }
      >
        <Upload className="mx-auto size-6 text-muted-foreground" aria-hidden />
        <div className="mt-2 text-sm font-medium">Drop a file, or click to browse</div>
        <div className="mt-1 text-xs text-muted-foreground">
          Tip: pick something you know well, so you can check stoa's answer.
        </div>
        <input
          ref={inputRef}
          aria-label="file"
          data-testid="wizard-file-input"
          type="file"
          multiple
          className="hidden"
          onChange={(e) => { take(e.target.files); e.target.value = ""; }}
        />
      </div>

      {pickedFiles.length > 0 && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <div className="key-label">{pickedFiles.length === 1 ? "1 file ready" : `${pickedFiles.length} files ready`}</div>
            <button className="text-[11.5px] text-muted-foreground hover:text-foreground" onClick={onClearFiles}>
              Clear
            </button>
          </div>
          {pickedFiles.map((f, i) => (
            <div key={`${f.name}-${i}`} className="flex items-center gap-2.5 rounded-[var(--radius)] border border-secondary-brand/40 bg-secondary-brand-soft px-3 py-2 text-[13px]">
              <FileText className="size-4 shrink-0 text-secondary-brand" aria-hidden />
              <span className="min-w-0 flex-1 truncate">{f.name}</span>
              <Check className="size-4 text-secondary-brand" aria-hidden />
            </div>
          ))}
          <p className="text-[11.5px] text-muted-foreground">
            We'll take you to Review on Finish — nothing is saved until you approve.
          </p>
        </div>
      )}
    </div>
  );
}

/** Step 3 — review. Staggered extracted-entity rows + "nothing saves until you say so" (design).
 *  Illustrative example entities kept generic + clearly hypothetical (not invented named companies). */
function ReviewStep() {
  const rows = [
    "A person mentioned across your files — Person (new)",
    "A project or product — Project (new)",
    "An organization already in your brain — Organization (update)",
  ];
  return (
    <div className="mt-4 space-y-2">
      {rows.map((t, i) => (
        <motion.div
          key={t}
          initial={{ opacity: 0, x: -8 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: i * 0.1 }}
          className="flex items-center gap-2.5 rounded-[9px] bg-secondary px-3 py-2.5 text-[13px]"
        >
          <span className="grid size-[18px] place-items-center rounded bg-primary">
            <Check className="size-3 text-primary-foreground" aria-hidden />
          </span>
          {t}
        </motion.div>
      ))}
      <p className="pt-1 text-xs text-muted-foreground">
        You'd uncheck anything wrong, then approve.{" "}
        <b className="text-ink-soft">Nothing saves until you say so.</b>
      </p>
    </div>
  );
}

/** Step 4 — ask. A mock cited Q&A with inline [n] badges (design's depth), phrased generically so
 *  it doesn't invent named entities. */
function InteractStep() {
  return (
    <div className="mt-4 rounded-[var(--radius)] bg-secondary p-3.5">
      <div className="text-xs text-muted-foreground">You ask:</div>
      <div className="mt-0.5 text-sm font-medium">"What's blocking the launch?"</div>
      <div className="my-2.5 h-px bg-border" />
      <div className="text-[13.5px] leading-relaxed">
        Three blockers: pricing sign-off <Cite n={1} />, the API integration <Cite n={2} />, and reseller
        approval <Cite n={3} />.
      </div>
      <p className="mt-2 text-[11.5px] text-muted-foreground">
        Click any [n] to see the exact source passage.
      </p>
    </div>
  );
}

function Cite({ n }: { n: number }) {
  return (
    <span className="mx-px inline-flex size-4 items-center justify-center rounded bg-primary-soft align-middle text-[10px] font-semibold text-primary">
      {n}
    </span>
  );
}
