import { useEffect, useRef, useState } from "react";
import { ArrowUp, Plus, Square } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * The Composer — stoa's one central input (Home + Interact share it), ported from the
 * design's `.composer` / `.ctx-pill` / `.ctx-add`. A big rounded "paper" input with a
 * terracotta focus ring, inline context pills (brain · model) in the footer, and the "+"
 * gesture that adds a document.
 *
 * BEHAVIORAL FIDELITY (matches the design's `Composer.tsx`, not library defaults):
 *   • Typing-animation placeholder: an absolutely-positioned OVERLAY (never the native
 *     `placeholder` attr) driven by a rAF typewriter — ~45ms/char, hold at full, cycle SAMPLES,
 *     with a `pulse-dot` caret. Active ONLY when wired AND `!focused && !text && !busy`, so it never
 *     competes with real input. Honors reduced-motion via the shared `.dot-live` guard.
 *   • Real in-place file picker: the "+" triggers a hidden
 *     `<input type=file multiple>` and reports the selected files via `onAddFiles` — NO navigation.
 *     (The design faked this by switching tabs; the user wants a real, in-place picker.) The
 *     older `onAdd` callback is still honored for the static/legacy shell.
 *
 * Wireable: pass `onSubmit` to turn it into a real input — it becomes a controlled
 * (via `value`/`onChange`) or self-managed textarea, submits on Enter (Shift+Enter = newline) or
 * the send button, and swaps the send button for a Stop control while `busy`. With no `onSubmit`
 * it stays the presentational shell (the Storybook story + design catalog).
 */

// Generic, inspiring sample prompts that type out in the placeholder (Claude-style: type → pause →
// delete → next). Deliberately generic (not brain-seeded) — they teach the range of ways to
// interact: ingest AND ask. Ported verbatim from the design's SAMPLES.
const SAMPLES = [
  "Add the meeting notes I just took…",
  "I read this article — save the key points",
  "What did we decide about pricing?",
  "Summarize everything on the Q3 launch",
  "Drop in a PDF and I'll connect it for you",
  "Who owns the reseller sign-off?",
];

/** Animated typing placeholder — types a sample, holds, deletes, moves on. Pauses while the user
 *  is focused/typing so it never competes with real input. A faithful port of the design's
 *  `useTypedPlaceholder`: a single rAF loop gated to ~45ms/tick, hold 34 ticks at full, 6-tick gap. */
function useTypedPlaceholder(active: boolean): string {
  const [text, setText] = useState("");
  const st = useRef({ i: 0, pos: 0, dir: 1 as 1 | -1, hold: 0 });
  useEffect(() => {
    if (!active) {
      setText("");
      return;
    }
    let raf = 0;
    let last = 0;
    const tick = (t: number) => {
      raf = requestAnimationFrame(tick);
      if (t - last < 45) return;
      last = t;
      const s = st.current;
      const full = SAMPLES[s.i];
      if (s.hold > 0) {
        s.hold--;
        return;
      }
      s.pos += s.dir;
      if (s.pos >= full.length) {
        s.pos = full.length;
        s.dir = -1;
        s.hold = 34;
      } else if (s.pos <= 0) {
        s.pos = 0;
        s.dir = 1;
        s.i = (s.i + 1) % SAMPLES.length;
        s.hold = 6;
      }
      setText(full.slice(0, s.pos));
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [active]);
  return text;
}

export function Composer({
  placeholder = "Ask anything, or drop in a document…",
  contextPills,
  onAdd,
  onAddFiles,
  fileAccept,
  onSubmit,
  value,
  onChange,
  busy = false,
  onStop,
  autoFocus,
  disabled = false,
  submitLabel = "Ask",
  staticPlaceholder = false,
  className,
}: {
  placeholder?: string;
  contextPills?: React.ReactNode;
  /** Legacy/static-shell "+" handler (e.g. navigate to Ingest). Only used when `onAddFiles` is absent. */
  onAdd?: () => void;
  /** Real in-place file picker: the "+" opens a hidden multi-file input; picked files
   *  are reported here. NO navigation. Takes precedence over `onAdd` when provided. */
  onAddFiles?: (files: File[]) => void;
  /** Optional `accept` for the hidden file input. */
  fileAccept?: string;
  /** Wire the input: called with the trimmed question on Enter / send. Omit for a static shell. */
  onSubmit?: (question: string) => void;
  /** Controlled value (optional — omit to let the Composer manage its own text). */
  value?: string;
  onChange?: (v: string) => void;
  busy?: boolean;
  onStop?: () => void;
  autoFocus?: boolean;
  disabled?: boolean;
  submitLabel?: string;
  /** Pin the composer to its plain placeholder — suppress the animated typing overlay even when
   *  empty/unfocused. The transcript composer sets this once the user has asked, so the typing
   *  animation is reserved for the truly-empty FIRST state and never "returns" mid-session. */
  staticPlaceholder?: boolean;
  className?: string;
}) {
  const [internal, setInternal] = useState("");
  const [focused, setFocused] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const wired = !!onSubmit;
  const text = value !== undefined ? value : internal;
  const setText = (v: string) => (onChange ? onChange(v) : setInternal(v));

  // The typing overlay is only for the real (wired) input — the static shell keeps its plain
  // placeholder. Active only when there's nothing typed, the box isn't focused, we're not busy, and
  // the caller hasn't pinned it static (no animation once the user has asked this session).
  const typingActive = wired && !staticPlaceholder && !focused && !text && !busy;
  const typed = useTypedPlaceholder(typingActive);

  const send = () => {
    const q = text.trim();
    if (!q || busy || disabled || !onSubmit) return;
    onSubmit(q);
    if (value === undefined) setInternal("");
  };

  const usePicker = !!onAddFiles;
  const onPlus = () => {
    if (usePicker) fileRef.current?.click();
    else onAdd?.();
  };

  return (
    <div
      className={cn(
        "relative rounded-[18px] border border-input bg-card p-4 shadow-sm transition-[border-color,box-shadow] focus-within:border-primary focus-within:ring-[3px] focus-within:ring-ring",
        "[box-shadow:inset_0_1px_0_var(--edge-highlight),var(--shadow-sm)]",
        className,
      )}
    >
      {/* Real in-place file input. Hidden; the "+" delegates a click here. Multiple by
          default so single AND multi-file selection both flow through one gesture, no navigation. */}
      {usePicker && (
        <input
          ref={fileRef}
          type="file"
          multiple
          accept={fileAccept}
          data-testid="composer-file-input"
          className="hidden"
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []);
            if (files.length) onAddFiles!(files);
            e.target.value = ""; // allow re-picking the same file
          }}
        />
      )}

      {/* Animated typing placeholder OVERLAY — only when wired + empty + unfocused + idle. Rendered
          over the (transparent-placeholder) textarea; pointer-events-none so it never blocks input. */}
      {typingActive && (
        <div
          aria-hidden
          data-testid="composer-typed-placeholder"
          className="pointer-events-none absolute left-4 top-4 right-4 text-[15.5px] leading-relaxed text-ink-faint"
        >
          {typed || placeholder}
          <span className="ml-px inline-block opacity-60 dot-live">▏</span>
        </div>
      )}

      <textarea
        rows={2}
        // With the animated overlay active we suppress the native placeholder so the two don't
        // stack; otherwise the native placeholder is the resting state (and the static shell's).
        placeholder={typingActive ? "" : placeholder}
        autoFocus={autoFocus}
        value={wired ? text : undefined}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        onChange={wired ? (e) => setText(e.target.value) : undefined}
        onKeyDown={
          wired
            ? (e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }
            : undefined
        }
        aria-label="Ask or add to your brain"
        className="w-full resize-none border-0 bg-transparent text-[15.5px] leading-relaxed text-foreground outline-none placeholder:text-ink-faint"
      />
      <div className="mt-2 flex items-center gap-2">
        <button
          type="button"
          onClick={onPlus}
          aria-label="Add documents"
          title="Add a document to this brain"
          className="grid size-[30px] place-items-center rounded-[9px] border border-line-strong bg-secondary text-muted-foreground transition-colors hover:border-primary/40 hover:bg-primary-soft hover:text-primary focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
        >
          <Plus className="size-4" aria-hidden />
        </button>
        {contextPills}
        <div className="ml-auto">
          {busy ? (
            <button
              type="button"
              onClick={onStop}
              aria-label="Stop"
              className="grid size-8 place-items-center rounded-[var(--radius-sm)] border border-line-strong bg-secondary text-foreground transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
            >
              <Square className="size-3.5" aria-hidden />
            </button>
          ) : wired ? (
            <button
              type="button"
              onClick={send}
              disabled={!text.trim() || disabled}
              aria-label="Send"
              className="grid size-8 place-items-center rounded-[var(--radius-sm)] bg-primary text-primary-foreground shadow-sm transition-colors hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:bg-secondary disabled:text-ink-faint disabled:shadow-none"
            >
              <ArrowUp className="size-4" aria-hidden />
            </button>
          ) : (
            <button
              type="button"
              className="inline-flex h-8 items-center rounded-[var(--radius-sm)] bg-primary px-4 text-[13px] font-medium text-primary-foreground shadow-sm transition-colors hover:bg-primary-hover focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
            >
              {submitLabel}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

/** An inline context pill (brain · model) for the composer footer. Ported from `.ctx-pill`. */
export function ContextPill({
  children,
  onClick,
  className,
  active,
  title,
  "aria-label": ariaLabel,
}: {
  children: React.ReactNode;
  onClick?: () => void;
  className?: string;
  /** Renders the pill in its "selected" treatment (used by the multi-select brain picker). */
  active?: boolean;
  title?: string;
  "aria-label"?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      aria-label={ariaLabel}
      className={cn(
        "inline-flex h-7 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
        active
          ? "border-primary/40 bg-primary-soft text-foreground"
          : "border-border bg-secondary text-ink-soft hover:border-line-strong hover:bg-surface-hover",
        className,
      )}
    >
      {children}
    </button>
  );
}
