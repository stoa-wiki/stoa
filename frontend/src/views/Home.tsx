import { useNavigate } from "react-router-dom";
import { motion } from "motion/react";
import { Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sparkles } from "lucide-react";
import { Composer, ContextPill } from "@/components/patterns/Composer";
import { BrainIcon } from "@/components/patterns/BrainIcon";
import { BrainCard } from "@/views/BrainCard";
import { listContainer } from "@/lib/motion";
import { useHostingEdition } from "@/hooks/useHostingEdition";
import { useOnboardingControls } from "@/components/onboarding/OnboardingManager";
import { useCreateBrain } from "@/components/brain/CreateBrainProvider";
import { useResolvedBrain } from "@/hooks/useResolvedBrain";
import { recordBrainUse } from "@/hooks/useBrainUsage";
import { useBrainState } from "@/state/BrainContext";

// Time-of-day greeting — a small warm touch (matches the design's "Good evening").
function greeting(): string {
  const h = new Date().getHours();
  if (h < 5) return "Good evening";
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

/**
 * The authenticated Home — CHAT-FIRST (the new IA over the existing brain-list + ask APIs). You land
 * on a greeting + a composer aimed at your MOST-USED brain (via `useResolvedBrain`), so you
 * can start thinking immediately without re-picking each session. Your other brains sit below as
 * calm recognition cards. With no brains, an empty state invites the first one. The top-bar brain
 * selector persists here too (rendered by the Topbar). Create-brain uses the shared popup.
 */
export function Home() {
  const navigate = useNavigate();
  const edition = useHostingEdition();
  const { openGuide } = useOnboardingControls();
  const { openCreateBrain } = useCreateBrain();
  const { setActiveBrainId, stagePendingFiles } = useBrainState();

  // The resolved (most-used → first) brain the home composer aims at — the delight of not re-picking.
  const { resolvedBrain, brains, isLoading, isError } = useResolvedBrain();
  const primary = resolvedBrain ?? brains[0];

  const open = (id: string) => {
    recordBrainUse(id);
    setActiveBrainId(id);
    navigate(`/brains/${id}`);
  };

  // Composer actions: ask jumps into the brain's Interact tab with the question seeded (?ask=…);
  // "+" opens a real in-place file picker, then stages the files for the primary brain's
  // Ingest tab (denoise/review flow) — the picker itself opens no navigation.
  const ask = (q: string) => {
    if (!primary) return;
    recordBrainUse(primary.id);
    setActiveBrainId(primary.id);
    navigate(`/brains/${primary.id}?ask=${encodeURIComponent(q)}`);
  };
  const addFiles = (files: File[]) => {
    if (!primary) return;
    recordBrainUse(primary.id);
    setActiveBrainId(primary.id);
    stagePendingFiles(files);
    navigate(`/brains/${primary.id}?tab=ingest`);
  };

  return (
    <div className="mx-auto max-w-[760px] px-6 pb-20 pt-[10vh]">
      {isLoading ? (
        <div className="flex justify-center py-16">
          <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
        </div>
      ) : isError ? (
        <div className="rounded-xl border border-destructive/40 bg-destructive-soft p-6 text-center">
          <p className="text-sm text-destructive">Couldn't load your brains. Refresh to try again.</p>
        </div>
      ) : brains.length === 0 || !primary ? (
        <EmptyHome onCreate={openCreateBrain} onTour={openGuide} />
      ) : (
        <>
          <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4 }}
            className="mb-6 text-center"
          >
            <h1 className="font-display text-[34px] tracking-[-0.03em]">{greeting()}.</h1>
            <p className="mt-1.5 text-[15px] text-ink-soft">
              Ask <span className="font-semibold text-foreground">{primary.name}</span> anything — or
              drop in a document to add to it.
            </p>
          </motion.div>

          <motion.div
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.4, delay: 0.08 }}
          >
            <Composer
              autoFocus
              onSubmit={ask}
              onAddFiles={addFiles}
              placeholder={`Ask ${primary.name}…`}
              contextPills={
                <ContextPill onClick={() => open(primary.id)}>
                  <BrainIcon seed={primary.id} size={11} tile={17} />
                  {primary.name}
                </ContextPill>
              }
            />
          </motion.div>

          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.16 }}>
            <div className="mb-3.5 mt-12 flex items-center justify-between">
              <h2 className="key-label">Your brains</h2>
              {/* A prominent "New brain" CTA (a real button, not a ghost text link). */}
              <Button size="sm" onClick={openCreateBrain}>
                <Plus className="size-4" aria-hidden /> New brain
              </Button>
            </div>
            <motion.div
              variants={listContainer}
              initial="hidden"
              animate="show"
              className="flex flex-col gap-2"
            >
              {brains.map((b) => (
                <BrainCard key={b.id} brain={b} edition={edition} onOpen={open} />
              ))}
            </motion.div>
          </motion.div>
        </>
      )}
    </div>
  );
}

function EmptyHome({ onCreate, onTour }: { onCreate: () => void; onTour: () => void }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4 }}
      className="pt-[6vh] text-center"
    >
      <h1 className="font-display text-[32px] tracking-[-0.025em]">Welcome to stoa.</h1>
      <p className="mx-auto mt-3 max-w-md text-[15px] text-ink-soft">
        A brain is a focused knowledge base — drop in documents and stoa builds a cited, connected
        wiki you can ask anything.
      </p>
      <div className="mt-7 flex flex-wrap justify-center gap-3">
        <Button size="lg" onClick={onCreate}>
          <Plus className="size-4" aria-hidden /> Create your first brain
        </Button>
        <Button size="lg" variant="secondary" onClick={onTour}>
          <Sparkles className="size-4" aria-hidden /> Quick setup
        </Button>
      </div>
    </motion.div>
  );
}
