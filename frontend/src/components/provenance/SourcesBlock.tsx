import { useNavigate } from "react-router-dom";
import { ArrowUpRight, FileText } from "lucide-react";
import { motion } from "motion/react";
import { listContainer, listItem } from "@/lib/motion";
import { sourceRoute, stoaUrlToRoute } from "@/lib/deeplink";
import type { SourceProvenance } from "@/api/types";

/**
 * The "Sources" block. Each `sources[]` entry (server-built, IDs-only) renders as a clickable
 * "view in stoa" hotlink that opens the exact source + passage in-app. We resolve the in-app route
 * in this order: (1) a SAME-ORIGIN `stoa_url` → SPA navigation (the canonical link, incl. its
 * #passage-{n} anchor); (2) otherwise, since we already hold the trusted `brain_id` + `source_id`,
 * build an in-app route from those (with the passage lifted from the absolute `stoa_url` when present)
 * — so the in-app hotlink works even when the configured public origin differs from the app host (dev
 * split-origin, or a proxied deploy); (3) if we have neither, degrade to a plain non-clickable row
 * (never a dead-end or fabricated link). External MCP clients still receive the absolute `stoa_url`.
 *
 * PRESENTATION: `sources[]` groups citations BY SOURCE DOC (the backend's
 * build_sources aggregates every citation number a source backs into one entry's `n[]`), so the
 * count "Sources (2)" = 2 documents (correct). The old UI crammed the raw citation indices
 * (`n.join(", ")` -> "2, 3, 4, 5") into a tiny circular badge, which read as ugly/confusing. Now
 * each source shows a leading ordinal (its position in the list) + a tidy "cited N times" pill
 * (N = how many passages of the answer that one doc backs), never the raw stacked index list.
 */
function resolveRoute(s: SourceProvenance): string | null {
  const sameOrigin = stoaUrlToRoute(s.stoa_url);
  if (sameOrigin) return sameOrigin;
  if (s.brain_id && s.source_id) {
    const passage = s.stoa_url.match(/#passage-(\d+)/);
    return sourceRoute(s.brain_id, s.source_id, passage ? Number(passage[1]) : undefined);
  }
  return null;
}

/** Append `?from=<conversationId>` to an in-app source route so SourceView's "Back to brain"
 *  can return to the ORIGIN conversation, not a fresh empty chat. Preserves any existing hash
 *  (`#passage-n`) by inserting the query BEFORE it. Omitted when there's no origin conversation (a
 *  source-less/no-conversation render) — the route is byte-identical to before. Never overwrites an
 *  existing query (our in-app routes carry none today, but be robust: append with `&`). */
function withFrom(route: string, from?: string): string {
  if (!from) return route;
  const hashAt = route.indexOf("#");
  const path = hashAt === -1 ? route : route.slice(0, hashAt);
  const hash = hashAt === -1 ? "" : route.slice(hashAt);
  const sep = path.includes("?") ? "&" : "?";
  return `${path}${sep}from=${encodeURIComponent(from)}${hash}`;
}

export function SourcesBlock({
  sources, originConversationId,
}: {
  sources: SourceProvenance[];
  // The conversation these sources were answered in. Carried onto the source deep-link as
  // `?from=<id>` so "Back to brain" returns to this thread. Undefined → the link is unchanged.
  originConversationId?: string;
}) {
  const navigate = useNavigate();
  if (sources.length === 0) return null;

  const open = (s: SourceProvenance) => {
    const route = resolveRoute(s);
    if (route) navigate(withFrom(route, originConversationId));
  };

  return (
    <div className="mt-4">
      <div className="key-label mb-2">Sources ({sources.length}) · click to open in stoa</div>
      <motion.div
        variants={listContainer}
        initial="hidden"
        animate="show"
        className="flex flex-col gap-1.5"
      >
        {sources.map((s, i) => {
          const route = resolveRoute(s);
          const clickable = !!route;
          const label = s.source_title || "(untitled source)";
          const Row = clickable ? motion.button : motion.div;
          // How many passages of the answer this ONE document backs (its citation count). The count
          // of DOCUMENTS is the block header ("Sources (N)"); this is per-doc citation frequency.
          const citedCount = s.n.length;
          return (
            <Row
              key={s.source_id || `src-${i}`}
              variants={listItem}
              // Expose every citation marker `[n]` this ONE source doc backs, space-separated,
              // so a later task can scroll to this row when an inline marker is clicked. Purely
              // additive — no visual/behavioral change.
              data-cite-n={s.n.join(" ")}
              {...(clickable
                ? {
                    onClick: () => open(s),
                    "aria-label": `Open ${label} in stoa`,
                    type: "button" as const,
                  }
                : {})}
              className={
                "edge-highlight flex items-center gap-3 rounded-[10px] border border-border bg-card px-3 py-2 text-left transition-colors" +
                (clickable ? " cursor-pointer hover:border-primary/40" : "")
              }
            >
              {/* Leading ordinal — this source's position in the list (a clean single number, never
                  the raw stacked citation indices the old UI showed). */}
              <span className="inline-flex size-5 shrink-0 items-center justify-center rounded-full bg-primary-soft text-[11px] font-semibold text-primary">
                {i + 1}
              </span>
              <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13px] font-medium">{label}</span>
                {s.brain_name && (
                  <span className="block truncate text-[11.5px] text-muted-foreground">
                    {s.brain_name}
                  </span>
                )}
              </span>
              {/* Per-source citation count as a tidy pill (e.g. "cited 4×") — replaces the ugly
                  vertically-stacked "2, 3, 4, 5" index list. Only shown when a doc backs >1 passage;
                  a single-citation source needs no count. */}
              {citedCount > 1 && (
                <span
                  className="shrink-0 rounded-full bg-secondary px-2 py-0.5 text-[10.5px] font-medium text-muted-foreground"
                  title={`This source backs ${citedCount} citations in the answer`}
                >
                  cited {citedCount}×
                </span>
              )}
              {clickable && <ArrowUpRight className="size-4 shrink-0 text-primary" aria-hidden />}
            </Row>
          );
        })}
      </motion.div>
    </div>
  );
}
