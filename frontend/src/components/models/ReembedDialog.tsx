import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { reembedBrain } from "../../api/client";

interface Props {
  open: boolean;
  brain: { id: string; name: string; sources?: number };
  targetModel: string;
  onOpenChange: (open: boolean) => void;
}

export function ReembedDialog({ open, brain, targetModel, onOpenChange }: Props) {
  const qc = useQueryClient();
  const docs = brain.sources ?? 0;
  const reembed = useMutation({
    mutationFn: () => reembedBrain(brain.id, targetModel),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["brains"] });
      qc.invalidateQueries({ queryKey: ["brain-models", brain.id] });
      onOpenChange(false);
    },
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Change “{brain.name}”’s embedding model</DialogTitle>
        </DialogHeader>
        <div className="space-y-3 text-sm text-muted-foreground">
          <p>
            This rebuilds how <strong>{brain.name}</strong> understands{" "}
            {docs ? <>all <strong>{docs} document{docs === 1 ? "" : "s"}</strong></> : <>its documents</>}{" "}
            using <span className="font-mono text-foreground">{targetModel.split("/").pop()}</span>.
          </p>
          <p>It runs in the <strong>background</strong>. On a paid provider this has a small cost;
             on your own machine it may take a few minutes.</p>
          <p>Your brain <strong>keeps working</strong> normally until it finishes — if anything goes
             wrong, <strong>nothing changes</strong> and you can safely try again.</p>
          <p className="text-xs">Do this to switch to a higher-quality embedding model, or to match
             another brain so they can be searched together.</p>
          {reembed.isError && (
            <p className="text-destructive">Couldn’t start the re-embed. Please try again.</p>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={reembed.isPending} onClick={() => reembed.mutate()}>
            {reembed.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />}
            Re-embed
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
