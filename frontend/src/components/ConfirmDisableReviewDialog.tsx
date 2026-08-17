import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";

/** Consent gate shown when the user turns OFF human review. Explains, plainly and accurately,
 *  what automatic approval does on their behalf. Confirm disables review; cancel keeps it on. */
export function ConfirmDisableReviewDialog({
  open, onConfirm, onCancel,
}: {
  open: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onCancel(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Turn off human review?</DialogTitle>
          <DialogDescription asChild>
            <div className="space-y-2 text-sm">
              <p>
                stoa will analyze each file and save it to your brain automatically. Close matches
                to entities you already have get merged for you.
              </p>
              <p>
                You can still watch progress and retry anything in Ingestion activity — and turn
                review back on anytime.
              </p>
            </div>
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="secondary" onClick={onCancel}>Keep review on</Button>
          <Button onClick={onConfirm}>Turn off review</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
