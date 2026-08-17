import { motion } from "motion/react";
import { ArrowRight, Users } from "lucide-react";
import { cn } from "@/lib/utils";
import { BrainIcon } from "@/components/patterns/BrainIcon";
import { LocationBadge, type HostingLocation } from "@/components/patterns/LocationBadge";
import { listItem } from "@/lib/motion";
import type { Brain } from "@/api/types";

/**
 * The dashboard "recognition card" for one brain — the ONE source of truth for the card treatment
 * (icon, name, hosting badge, description, OWNED-vs-SHARED accent, ArrowRight). Home's brain list and
 * the Storybook story both render THIS, so the treatment can't drift between them.
 *
 * Ownership at a glance: an OWNED brain is the calm default (no accent). A SHARED-with-me brain wears
 * a subtle verdigris LEFT edge-accent PLUS a "Shared by {name}" line with a Users icon — so it's
 * distinguishable by TEXT + ICON, never hue alone (colorblind-safe). The shared context is also folded
 * into the button's accessible name so a screen-reader user hears it, not just sighted users.
 *
 * A `motion.button` carrying the shared `listItem` stagger variant + a small hover nudge (the existing
 * Home behavior). Drop it inside a `listContainer` (`initial="hidden" animate="show"`) to get the cascade.
 */
export function BrainCard({
  brain,
  edition,
  onOpen,
}: {
  brain: Brain;
  edition: HostingLocation;
  onOpen: (id: string) => void;
}) {
  const sharedBy = brain.shared_by?.name ?? "someone";
  return (
    <motion.button
      variants={listItem}
      whileHover={{ x: 2 }}
      onClick={() => onOpen(brain.id)}
      aria-label={brain.shared ? `Open ${brain.name}, shared by ${sharedBy}` : `Open ${brain.name}`}
      className={cn(
        "edge-highlight flex items-center gap-3.5 rounded-[var(--radius)] border border-border bg-card px-4 py-3 text-left shadow-sm transition-colors hover:border-primary/30",
        // SHARED-with-me → subtle verdigris left edge-accent (the collaboration hue). OWNED stays the
        // calm default (no accent) so the shared card is the one that stands out. Color is never the
        // only signal — the "Shared by …" line + Users icon below carry it too.
        brain.shared && "border-l-[3px] border-l-brain-shared",
      )}
    >
      <BrainIcon seed={brain.id} size={17} tile={38} />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2.5">
          <span className="font-display text-[15.5px]">{brain.name}</span>
          <LocationBadge location={edition} size="sm" />
        </div>
        <div className="truncate text-[12.5px] text-muted-foreground">
          {brain.description || <span className="italic">No description</span>}
        </div>
        {brain.shared && (
          <div className="mt-0.5 flex items-center gap-1 truncate text-[11.5px] text-muted-foreground">
            {/* Icon carries the verdigris (3:1 UI-legible); the label stays a readable muted token
                (AA for small text). Text + icon = colorblind-safe, not hue-only. */}
            <Users className="size-3 shrink-0 text-brain-shared" aria-hidden />
            <span className="truncate">Shared by {sharedBy}</span>
          </div>
        )}
      </div>
      <ArrowRight className="size-4 text-muted-foreground" aria-hidden />
    </motion.button>
  );
}
