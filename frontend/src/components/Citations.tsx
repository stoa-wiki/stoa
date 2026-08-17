import { motion } from "motion/react";
import { listContainer, listItem } from "@/lib/motion";
import { CiteMarker } from "@/components/patterns/CiteMarker";
import type { Citation } from "../api/types";

export function Citations({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) return null;
  // Show the brain label only when the answer spans >= 2 distinct brains (keyed on the stable
  // brain_id, not the display name — two same-named brains still count as two). Single-brain and
  // legacy payloads (no brain_id) stay clean: "[n] source_title".
  const multiBrain =
    new Set(citations.map((c) => c.brain_id).filter(Boolean)).size >= 2;
  return (
    <div>
      <div className="key-label mb-1.5">Citations</div>
      <motion.ul variants={listContainer} initial="hidden" animate="show" className="space-y-1">
        {citations.map((c) => (
          <motion.li
            key={c.n}
            variants={listItem}
            className="flex items-baseline gap-1.5 text-sm text-muted-foreground"
          >
            {/* Inline terracotta cite-marker (design .cite-marker) — the numbered source chip. */}
            <CiteMarker n={c.n} />
            <span>
              {c.source_title || c.ref}
              {multiBrain && (c.brain_name || c.brain_id) && (
                <span className="text-muted-foreground/70"> · {c.brain_name || "brain"}</span>
              )}
            </span>
          </motion.li>
        ))}
      </motion.ul>
    </div>
  );
}
