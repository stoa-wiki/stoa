import * as React from "react";
import { useState } from "react";
import { Loader2 } from "lucide-react";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/**
 * The app's first type-to-confirm destructive dialog (GitHub-style "Danger Zone" gate). Generic +
 * reusable on purpose — ANY future irreversible action can reuse it: pass the blast-radius body as
 * `children`, the exact `confirmPhrase` the user must type, and an `onConfirm` handler.
 *
 * Guardrails baked in:
 *   • the confirm button (variant="destructive", RIGHT) stays DISABLED until the typed text — trimmed
 *     — EXACTLY equals confirmPhrase (also trimmed). A stray space or wrong case keeps it locked.
 *   • Cancel (variant="ghost", LEFT) and Esc/overlay both dismiss.
 *   • a pending spinner runs while the action is in flight (button + input disabled), so a slow
 *     network can't be double-fired.
 *   • closing resets the typed text, so a re-open never starts from a stale match.
 *   • `error` renders inline (above the footer) so a failed action shows a reason without dismissing.
 */
export function ConfirmDangerDialog({
  open, onOpenChange, title, children, confirmPhrase, confirmLabel = "Delete",
  pending = false, error = null, onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** The blast-radius explanation — what exactly gets destroyed, and that it can't be undone. */
  children: React.ReactNode;
  /** The exact text the user must type to arm the confirm button (compared trimmed, case-sensitive). */
  confirmPhrase: string;
  confirmLabel?: string;
  pending?: boolean;
  /** An inline failure message shown above the footer (the dialog stays open so the user can retry). */
  error?: string | null;
  onConfirm: () => void;
}) {
  const [typed, setTyped] = useState("");
  const matches = typed.trim() === confirmPhrase.trim();
  const canConfirm = matches && !pending;

  // Reset the typed text whenever the dialog closes so a re-open starts blank (never a stale match).
  const handleOpenChange = (next: boolean) => {
    if (!next) setTyped("");
    onOpenChange(next);
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription asChild>
            <div className="space-y-2 text-sm">{children}</div>
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-1.5">
          {/* Flow as a normal wrapping sentence (block + explicit spaces), NOT the Label's default
              single-line `flex items-center` — a long confirmPhrase used to wrap into a mono block
              while "Type"/"to confirm" hung mid-height beside it. `break-words` keeps a long unbroken
              name from overflowing the dialog. */}
          <Label htmlFor="confirm-danger-input" className="block text-sm font-normal leading-relaxed">
            Type{" "}
            <span className="font-mono font-semibold break-words text-foreground">{confirmPhrase}</span>{" "}
            to confirm
          </Label>
          <Input
            id="confirm-danger-input"
            value={typed}
            autoComplete="off"
            autoFocus
            disabled={pending}
            aria-label={`Type ${confirmPhrase} to confirm`}
            onChange={(e) => setTyped(e.target.value)}
            // Keyboard parity with the button: Enter submits only once the phrase matches.
            onKeyDown={(e) => { if (e.key === "Enter" && canConfirm) onConfirm(); }}
          />
        </div>

        {error && <p className="text-sm text-destructive">{error}</p>}

        <DialogFooter>
          <Button variant="ghost" onClick={() => handleOpenChange(false)}>Cancel</Button>
          <Button variant="destructive" disabled={!canConfirm} onClick={onConfirm}>
            {pending && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
