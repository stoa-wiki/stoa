import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { motion } from "motion/react";
import { ArrowRight, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import {
  Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { createBrain } from "@/api/client";
import { useBrainState } from "@/state/BrainContext";

/**
 * The shared "Create a brain" popup. One home for the create flow so every entry point — the
 * homepage "New brain" button, the brain-switch dropdown's "+ Create new" — opens the
 * SAME clean, pleasant modal. Refinements applied here:
 *   • Description is marked OPTIONAL in the field HEADING (not just the hint).
 *   • Honest copy about the description: stoa does NOT auto-generate a brain description today
 *     (verified against the backend — no brain-description generation exists), so the copy says the
 *     description only *steers* how documents are read and can be left blank + added later — it does
 *     NOT over-promise auto-generation. (Backlog: real auto-description → Horizon.)
 *   • Tasteful micro-interactions (spring-in fields, whileTap on the CTA) — decorative icon/color
 *     pickers from the design are deliberately OUT of scope.
 * On success it selects the new brain and navigates to its Ingest tab (the natural next step).
 */
export function CreateBrainDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  /** Optional hook after a brain is created (e.g. to refresh a list). Navigation happens regardless. */
  onCreated?: (brainId: string) => void;
}) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { setActiveBrainId } = useBrainState();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");

  const create = useMutation({
    mutationFn: () => createBrain(name.trim(), description.trim()),
    onSuccess: (brain) => {
      qc.invalidateQueries({ queryKey: ["brains"] });
      setName("");
      setDescription("");
      onOpenChange(false);
      onCreated?.(brain.id);
      setActiveBrainId(brain.id);
      navigate(`/brains/${brain.id}?tab=ingest`);
    },
  });

  const error = create.isError
    ? (create.error as Error).message.replace(/^API \d+:\s*/, "") || "Couldn't create the brain."
    : null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="font-display text-xl">Create a brain</DialogTitle>
        </DialogHeader>
        <p className="-mt-1 text-sm text-muted-foreground">
          A focused knowledge base for one area of your life or work.
        </p>

        <motion.div
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2 }}
          className="space-y-2"
        >
          <Label htmlFor="brain-name">Name</Label>
          <Input
            id="brain-name"
            value={name}
            autoFocus
            onChange={(e) => setName(e.target.value)}
            placeholder="Name — e.g. Product & Strategy"
            onKeyDown={(e) => {
              if (e.key === "Enter" && name.trim()) create.mutate();
            }}
          />
        </motion.div>

        <motion.div
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2, delay: 0.05 }}
          className="space-y-2"
        >
          {/* OPTIONAL lives in the heading, not just the hint. */}
          <Label htmlFor="brain-description" className="flex items-center gap-1.5">
            Description
            <span className="text-[11px] font-normal text-muted-foreground">(optional)</span>
          </Label>
          <Textarea
            id="brain-description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What's it about? Leave blank if you like."
            rows={2}
          />
          {/* Honest copy — stoa does NOT auto-generate the description today (verified); it only
              steers how documents are understood. So we tell the truth: add it now, or later. */}
          <p className="text-[11.5px] leading-relaxed text-muted-foreground">
            A short description helps stoa understand your documents. You can leave it blank now and
            add one anytime in the brain's Settings.
          </p>
        </motion.div>

        {error && <p className="text-sm text-destructive">{error}</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <motion.div whileTap={{ scale: 0.97 }}>
            <Button disabled={!name.trim() || create.isPending} onClick={() => create.mutate()}>
              {create.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />}
              Create brain <ArrowRight className="size-4" aria-hidden />
            </Button>
          </motion.div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
