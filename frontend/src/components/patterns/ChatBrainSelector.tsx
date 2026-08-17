import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, Home, Plus, X } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { BrainIcon } from "@/components/patterns/BrainIcon";
import { ContextPill } from "@/components/patterns/Composer";
import { listBrains } from "@/api/client";
import { useBrainState } from "@/state/BrainContext";

/**
 * The chat brain selector — MULTI-SELECT.
 *
 * The earlier bug: the selector was a single-brain crumb that called `openBrain`/navigated away on
 * click, so you couldn't ask across brains and every click bounced you off the chat surface. This
 * rebuild:
 *   • lets you ask across SEVERAL brains at once — the active brain plus any you add, driving
 *     BrainContext's `combinedBrainIds` → the backend's `also_brain_ids` (`AskRequest` supports it,
 *     `useAskStream` already threads `alsoBrainIds`);
 *   • STAYS on the chat surface — selecting/deselecting NEVER navigates (the reported bug);
 *   • keeps the design popover mechanics/vibe — a small card that opens UPWARD (`side="top"`),
 *     closes on outside-click / Esc (Radix Popover), spring-in;
 *   • shows the active + added brains as chips right in the composer footer, each added chip
 *     removable in one click.
 *
 * The active brain is always in the set and can't be removed here (you're inside its workspace);
 * added brains are the "also ask" set. This is purely selection state — no data is faked.
 *
 * NO LAYOUT JUMP on select. The old order was [active chip][added chips][trigger],
 * so adding/removing a brain shifted the trigger sideways and the open popover (anchored to it)
 * visibly jumped. Now the TRIGGER is the STABLE LEADING ANCHOR (rendered first), and the brain
 * chips flow AFTER it — so the trigger's screen position is invariant to the chip count and the
 * popover stays put. The row reserves a fixed min-height so 1→N chips doesn't reflow the composer.
 */
export function ChatBrainSelector({ activeBrainId }: { activeBrainId: string }) {
  const [open, setOpen] = useState(false);
  const { combinedBrainIds, toggleCombined } = useBrainState();
  const { data: brains = [] } = useQuery({ queryKey: ["brains"], queryFn: listBrains });

  const active = brains.find((b) => b.id === activeBrainId);
  const added = combinedBrainIds
    .map((id) => brains.find((b) => b.id === id))
    .filter((b): b is NonNullable<typeof b> => !!b && b.id !== activeBrainId);

  const isSelected = (id: string) => id === activeBrainId || combinedBrainIds.includes(id);
  const selectedCount = 1 + added.length;

  return (
    <div data-testid="chat-brain-chips" className="flex min-h-7 min-w-0 flex-wrap items-center gap-1.5">
      {/* The add/choose trigger — the STABLE ANCHOR (rendered FIRST so chips appending after it never
          shift its position → the popover can't jump). Opens the multi-select popover UPWARD. Never
          navigates. */}
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            aria-haspopup="menu"
            aria-label={added.length ? "Choose brains" : "Add a brain to ask across"}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded-lg border border-dashed border-line-strong bg-transparent px-2 text-xs font-medium text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 data-[state=open]:border-primary/40 data-[state=open]:text-foreground"
          >
            <Plus className="size-3.5" aria-hidden />
            {added.length ? `+${added.length}` : "Add brain"}
            <ChevronDown className="size-3 opacity-60" aria-hidden />
          </button>
        </PopoverTrigger>
        <PopoverContent
          side="top"
          align="start"
          sideOffset={8}
          className="w-[264px] p-1.5"
          role="menu"
        >
          <div className="key-label px-2 pb-1 pt-1.5">Ask across brains</div>
          <p className="px-2 pb-1.5 text-[11px] leading-snug text-muted-foreground">
            Pick more than one — stoa answers from all selected brains at once.
          </p>
          {brains.map((b) => {
            const selected = isSelected(b.id);
            const isActive = b.id === activeBrainId;
            return (
              <button
                key={b.id}
                type="button"
                role="menuitemcheckbox"
                aria-checked={selected}
                aria-label={b.name}
                // The active brain stays selected (you're in its workspace); toggling it is a no-op.
                disabled={isActive}
                onClick={() => { if (!isActive) toggleCombined(b.id); }}
                className="flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left transition-colors hover:bg-surface-hover disabled:cursor-default disabled:opacity-100"
              >
                <BrainIcon seed={b.id} size={13} tile={22} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13.5px] font-medium">{b.name}</span>
                  {isActive && (
                    <span className="flex items-center gap-1 text-[10.5px] text-muted-foreground">
                      <Home className="size-2.5 opacity-70" aria-hidden />
                      this brain
                    </span>
                  )}
                </span>
                <span
                  className={
                    "grid size-[18px] shrink-0 place-items-center rounded border " +
                    (selected ? "border-primary bg-primary text-primary-foreground" : "border-line-strong")
                  }
                  aria-hidden
                >
                  {selected && <Check className="size-3" />}
                </span>
              </button>
            );
          })}
          {selectedCount > 1 && (
            <p className="px-2 pb-1 pt-1.5 text-[11px] text-muted-foreground">
              Asking across {selectedCount} brains.
            </p>
          )}
        </PopoverContent>
      </Popover>

      {/* Active brain chip — always present, not removable from here (you're INSIDE its workspace;
          Interact/Ingest/Wiki/Settings all follow it). Rendered AFTER the anchor trigger so the
          trigger's position (and its open popover) never shifts as chips change.
          Anchor cue — the earlier bug was that this chip looked IDENTICAL to the removable
          "also ask" chips, so its missing "×" read as broken/stuck rather than intentional. It now
          wears a small Home glyph ("you're in this brain's home/workspace") + an "always included"
          tooltip + sr-only text, so the absence of a remove button reads as "anchored", not broken. */}
      {active && (
        <ContextPill active title="You're in this brain — always included">
          <Home className="size-3 shrink-0 opacity-70" aria-hidden />
          <BrainIcon seed={active.id} size={11} tile={17} />
          <span className="max-w-[150px] truncate">{active.name}</span>
          <span className="sr-only">— you're in this brain, always included</span>
        </ContextPill>
      )}

      {/* Added brains — the "also ask" set. Each chip is removable in one click. */}
      {added.map((b) => (
        <span
          key={b.id}
          className="inline-flex h-7 items-center gap-1 rounded-lg border border-primary/40 bg-primary-soft pl-2.5 pr-1 text-xs font-medium text-foreground"
        >
          <BrainIcon seed={b.id} size={11} tile={17} />
          <span className="max-w-[130px] truncate">{b.name}</span>
          <button
            type="button"
            aria-label={`Remove ${b.name}`}
            onClick={() => toggleCombined(b.id)}
            className="ml-0.5 grid size-4 place-items-center rounded text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground"
          >
            <X className="size-3" aria-hidden />
          </button>
        </span>
      ))}
    </div>
  );
}
