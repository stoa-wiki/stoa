import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowLeft, ArrowRight, GitMerge, MessageSquare, Sparkles, Upload, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Mark } from "@/components/patterns/Wordmark";

/**
 * The FIRST first-run popup: a quick, low-pressure glance at WHAT stoa is, before we ask
 * anyone to set anything up. Faithful port of the design's `WelcomeTour` (4 slides, dots, skip).
 * On the last slide, "Set me up" hands off to GuidedSetup — so a first-timer never sees two popups
 * stacked. Presentational; the parent owns open state + the server-side onboarding flag.
 */
const SLIDES = [
  { icon: Upload, title: "Drop in anything you read", body: "PDFs, transcripts, emails, notes, links. You don't tag or organize — stoa reads each one and does the work.", tone: "1" as const },
  { icon: GitMerge, title: "It builds one connected picture", body: "stoa pulls out the facts, recognizes the same thing across sources, and links everything into a maintained knowledge graph — not a pile of files.", tone: "2" as const },
  { icon: MessageSquare, title: "Ask it — with receipts", body: "Every answer is cited to the exact passage and shows how it was found. Your reading finally compounds into something you can question.", tone: "1" as const },
  { icon: Sparkles, title: "Yours, and everywhere", body: "It runs on your machine, your data stays yours, and you can reach it from Claude, ChatGPT, your editor — or share a brain with your team.", tone: "2" as const },
];

export function WelcomeTour({
  open,
  onSkip,
  onSetup,
}: {
  open: boolean;
  onSkip: () => void;
  onSetup: () => void;
}) {
  const [i, setI] = useState(0);
  const last = i === SLIDES.length - 1;
  const sl = SLIDES[i];
  const Icon = sl.icon;
  const col = sl.tone === "2" ? "var(--secondary-brand)" : "var(--primary)";
  const soft = sl.tone === "2" ? "var(--secondary-brand-soft)" : "var(--primary-soft)";

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onSkip(); }}>
      <DialogContent showCloseButton={false} className="w-[min(460px,100%)] gap-0 overflow-hidden p-0">
        <DialogTitle className="sr-only">Welcome to stoa</DialogTitle>
        <div className="flex items-center justify-between px-4 pt-3.5">
          <div className="flex items-center gap-2">
            <Mark size={18} />
            <span className="text-xs text-muted-foreground">Welcome to stoa</span>
          </div>
          <Button variant="ghost" size="sm" onClick={onSkip}>
            Skip <X className="size-3.5" aria-hidden />
          </Button>
        </div>

        <div className="min-h-[210px] px-7 pb-2 pt-4">
          <AnimatePresence mode="wait">
            <motion.div
              key={i}
              initial={{ opacity: 0, x: 14 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -14 }}
              transition={{ duration: 0.2 }}
            >
              <div
                className="mb-4 flex size-[52px] items-center justify-center rounded-[14px]"
                style={{ background: soft, color: col }}
              >
                <Icon className="size-[26px]" aria-hidden />
              </div>
              <div className="font-display text-[23px] tracking-[-0.02em]">{sl.title}</div>
              <p className="mt-2.5 text-[14.5px] leading-[1.6] text-ink-soft">{sl.body}</p>
            </motion.div>
          </AnimatePresence>
        </div>

        <div className="flex items-center justify-between px-5 pb-4.5 pt-3">
          <div className="flex gap-1.5">
            {SLIDES.map((_, k) => (
              <button
                key={k}
                onClick={() => setI(k)}
                aria-label={`Slide ${k + 1}`}
                className="h-[7px] rounded-full transition-all"
                style={{
                  width: k === i ? 20 : 7,
                  background: k === i ? "var(--primary)" : "var(--line-strong)",
                }}
              />
            ))}
          </div>
          <div className="flex gap-2">
            {i > 0 && (
              <Button variant="ghost" size="sm" onClick={() => setI(i - 1)}>
                <ArrowLeft className="size-3.5" aria-hidden /> Back
              </Button>
            )}
            {last ? (
              <Button size="sm" onClick={onSetup}>
                <Sparkles className="size-3.5" aria-hidden /> Set me up
              </Button>
            ) : (
              <Button size="sm" onClick={() => setI(i + 1)}>
                Next <ArrowRight className="size-3.5" aria-hidden />
              </Button>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
