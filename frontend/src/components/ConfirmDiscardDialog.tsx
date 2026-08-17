import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";

/** Confirmation before discarding an analyzed-but-unsaved source. Shows the stakes (entity/claim
 *  counts) when they're known (from the review panel); omits them when invoked from the activity
 *  panel where the plan isn't loaded. */
export function ConfirmDiscardDialog({
  open, title, entityCount, claimCount, onConfirm, onCancel,
}: {
  open: boolean;
  title: string;
  entityCount?: number;
  claimCount?: number;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const hasCounts = entityCount !== undefined && claimCount !== undefined;
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onCancel(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Discard the analysis of {title}?</DialogTitle>
          <DialogDescription asChild>
            <div className="space-y-2 text-sm">
              {hasCounts ? (
                <p>The {entityCount} entities and {claimCount} claims stoa found won't be saved.</p>
              ) : (
                <p>It won't be saved.</p>
              )}
              <p>Your original file stays in your uploads, so you can re-analyze anytime.</p>
            </div>
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="secondary" onClick={onCancel}>Keep analysis</Button>
          <Button variant="destructive" onClick={onConfirm}>Discard</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
