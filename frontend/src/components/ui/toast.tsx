import { useSyncExternalStore } from "react";
import { AnimatePresence, motion } from "motion/react";
import { AlertTriangle, CheckCircle2, Info } from "lucide-react";
import { springModal } from "@/lib/motion";

/**
 * Toast primitive — the transient bottom-right notification stack, ported from the
 * design's `Toasts` + store `toast()` (ui.tsx:208, store.tsx:130). A small MODULE store
 * (subscribe/getSnapshot) so `toast(text, tone)` fires from anywhere — a hook, an event
 * handler, a fetch's catch — with NO provider to wire. `<Toaster />` (mount once near the
 * app root) renders the live stack; each toast auto-dismisses. Resilient by design: a bad
 * call can't throw into the caller, and the render degrades to nothing if the store is empty.
 */
export type ToastTone = "ok" | "info" | "warn" | "danger";
export interface Toast {
  id: number;
  text: string;
  tone: ToastTone;
}

const DISMISS_MS = 3400;

let toasts: Toast[] = [];
const listeners = new Set<() => void>();
let seq = 0;

function emit() {
  for (const l of listeners) l();
}

function subscribe(cb: () => void) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

function getSnapshot() {
  return toasts;
}

/** Remove a toast by id (used by the auto-dismiss timer + the manual close). */
export function dismissToast(id: number) {
  toasts = toasts.filter((t) => t.id !== id);
  emit();
}

/**
 * Push a toast. `tone` defaults to "ok". Returns the id (so a caller can dismiss early).
 * Never throws — a malformed call is swallowed so a notification can't crash a flow.
 */
export function toast(text: string, tone: ToastTone = "ok"): number {
  const id = ++seq;
  try {
    toasts = [...toasts, { id, text, tone }];
    emit();
    // setTimeout is unavailable in some SSR/edge contexts — guard it.
    if (typeof setTimeout === "function") {
      setTimeout(() => dismissToast(id), DISMISS_MS);
    }
  } catch {
    // A notification must never break the caller. Swallow and move on.
  }
  return id;
}

/** Test-only: clear the store between cases. */
export function __resetToasts() {
  toasts = [];
  seq = 0;
  emit();
}

/** Test-only: the current toast store (the auto-dismiss contract, decoupled from the
 *  AnimatePresence exit animation which doesn't progress under fake timers). */
export function __getToasts(): readonly Toast[] {
  return toasts;
}

const TONE_ICON: Record<ToastTone, typeof CheckCircle2> = {
  ok: CheckCircle2,
  info: Info,
  warn: AlertTriangle,
  danger: AlertTriangle,
};
const TONE_COLOR: Record<ToastTone, string> = {
  ok: "var(--success)",
  info: "var(--info)",
  warn: "var(--warn)",
  danger: "var(--destructive)",
};

/**
 * The live toast stack. Mount ONCE near the app root. Bottom-right, elevated surface, springy
 * enter/exit (the design's modal spring). aria-live=polite so screen readers announce it.
 */
export function Toaster() {
  const items = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
  return (
    <div
      role="status"
      aria-live="polite"
      className="pointer-events-none fixed right-5 bottom-5 z-[90] flex max-w-[360px] flex-col items-end gap-2"
    >
      <AnimatePresence>
        {items.map((t) => {
          const Icon = TONE_ICON[t.tone];
          return (
            <motion.div
              key={t.id}
              initial={{ opacity: 0, y: 16, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 8, scale: 0.98 }}
              transition={springModal}
              onClick={() => dismissToast(t.id)}
              className="pointer-events-auto flex cursor-pointer items-center gap-2.5 rounded-[10px] border border-line-strong bg-elevated px-3.5 py-2.5 text-[13.5px] font-medium text-foreground shadow-pop"
            >
              <Icon className="size-[15px] shrink-0" style={{ color: TONE_COLOR[t.tone] }} aria-hidden />
              {t.text}
            </motion.div>
          );
        })}
      </AnimatePresence>
    </div>
  );
}
