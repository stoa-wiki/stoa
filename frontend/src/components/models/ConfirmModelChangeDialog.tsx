import { useEffect, useState } from "react";
import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";

export interface ModelChange {
  stage: string;
  from: string;
  to: string;
}

export interface ValidationResult {
  ok: boolean;
  message: string;
}

const VERIFY_FAILED: ValidationResult = {
  ok: false,
  message: "Couldn’t verify the provider — check the key / settings and try again.",
};

/** Confirmation before applying model changes (instance or per-brain). Lists each stage that's
 *  changing as "stage: from → to", and — when a provider switch leaves the embedder behind —
 *  warns that the embedder won't auto-change so retrieval keeps working.
 *
 *  Apply is GATED on a successful provider validation: when `validate` is given, the dialog runs
 *  it on open (and on Re-check) and only enables Apply once it returns {ok:true}. This prevents
 *  persisting a config whose key/credentials don't work or whose model isn't reachable (which would
 *  otherwise silently fall back to the prior provider). Callers without a `validate` keep the old
 *  immediate-Apply behavior. */
export function ConfirmModelChangeDialog({
  open, changes, embedderWarning, validate, onConfirm, onOpenChange,
}: {
  open: boolean;
  changes: ModelChange[];
  embedderWarning?: boolean;
  validate?: () => Promise<ValidationResult>;
  onConfirm: () => void;
  onOpenChange: (open: boolean) => void;
}) {
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<ValidationResult | null>(null);

  // Run validation whenever the dialog opens. Without a validator, Apply is enabled immediately.
  useEffect(() => {
    if (!open || !validate) {
      setResult(null);
      setChecking(false);
      return;
    }
    let cancelled = false;
    setChecking(true);
    setResult(null);
    validate()
      .then((r) => { if (!cancelled) setResult(r); })
      .catch(() => { if (!cancelled) setResult(VERIFY_FAILED); })
      .finally(() => { if (!cancelled) setChecking(false); });
    return () => { cancelled = true; };
  }, [open, validate]);

  function recheck() {
    if (!validate) return;
    setChecking(true);
    setResult(null);
    validate()
      .then(setResult)
      .catch(() => setResult(VERIFY_FAILED))
      .finally(() => setChecking(false));
  }

  const applyDisabled = !!validate && (checking || !result?.ok);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Apply model changes?</DialogTitle>
          <DialogDescription asChild>
            <div className="space-y-2 text-sm">
              {changes.length ? (
                <ul className="space-y-1">
                  {changes.map((c) => (
                    <li key={c.stage} className="font-mono text-xs text-foreground">
                      <span className="capitalize">{c.stage}</span>: {c.from} → {c.to}
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No changes to apply.</p>
              )}
              {embedderWarning && (
                <p className="rounded-md border border-amber-500/40 bg-amber-500/10 p-2 text-xs text-foreground">
                  Heads up: this brain&rsquo;s embedder won&rsquo;t change automatically. If you
                  switched providers, you may need to re-embed (see the Embedder section) so
                  retrieval keeps working.
                </p>
              )}
              {validate && (
                <div className="text-xs">
                  {checking ? (
                    <span className="flex items-center gap-1 text-muted-foreground">
                      <Loader2 className="size-3.5 animate-spin" aria-hidden />
                      Checking the provider &amp; model are reachable…
                    </span>
                  ) : result?.ok ? (
                    <span className="flex items-center gap-1 text-emerald-600">
                      <CheckCircle2 className="size-3.5" aria-hidden /> {result.message}
                    </span>
                  ) : result ? (
                    <span className="flex flex-col items-start gap-1">
                      <span className="flex items-center gap-1 text-destructive">
                        <XCircle className="size-3.5" aria-hidden /> {result.message}
                      </span>
                      <button type="button" onClick={recheck}
                              className="text-muted-foreground underline underline-offset-2">
                        Re-check
                      </button>
                    </span>
                  ) : null}
                </div>
              )}
            </div>
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="secondary" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={applyDisabled} onClick={onConfirm}>Apply</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
