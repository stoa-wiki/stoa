import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { listBrains } from "@/api/client";
import { useBrainState } from "@/state/BrainContext";
import { pickMostUsed, useBrainUsage } from "@/hooks/useBrainUsage";
import type { Brain } from "@/api/types";

/** Pull the brain id out of a /brains/:id[/...] path, else null (a global page like Home/Connect). */
export function brainIdFromPath(pathname: string): string | null {
  const m = pathname.match(/^\/brains\/([^/]+)/);
  return m ? m[1] : null;
}

/**
 * Resolve "which brain is the user working in right now", so the top-bar brain selector can persist
 * EVERYWHERE — not only inside `/brains/:id`, but on the homepage and Connect too. Resolution
 * order: the brain in the URL path → the context's active brain → the MOST-USED brain (from
 * `useBrainUsage`) → the first brain. Once resolved, it auto-selects that brain into context so the
 * homepage composer + the top-bar pill both aim at it without the user re-picking each session.
 *
 * Returns the resolved brain (and id) plus the loaded list, so callers (Topbar, Home) share one
 * source of truth. Resilient: while brains load / on error it returns null and the caller shows its
 * own loading/empty state.
 */
export function useResolvedBrain(): {
  resolvedId: string | null;
  resolvedBrain: Brain | undefined;
  brains: Brain[];
  isLoading: boolean;
  isError: boolean;
} {
  const { pathname } = useLocation();
  const pathId = brainIdFromPath(pathname);
  const { activeBrainId, setActiveBrainId } = useBrainState();
  const { usage } = useBrainUsage();

  const { data: brains = [], isLoading, isError } = useQuery({
    queryKey: ["brains"],
    queryFn: listBrains,
  });

  const ids = brains.map((b) => b.id);
  // The best default when nothing is explicitly active: most-used, else the first brain.
  const preferred = pickMostUsed(usage, ids) ?? ids[0];

  // Resolve: path wins (deep-linked), else the active brain if it still exists, else the preferred.
  const activeStillExists = activeBrainId && ids.includes(activeBrainId);
  const resolvedId = pathId ?? (activeStillExists ? activeBrainId : preferred) ?? null;

  // Auto-select the resolved brain into context so the selector + composer stay in sync app-wide.
  // Only write when it actually differs, to avoid a render loop (setActiveBrainId is stable enough
  // for this guard — it filters combined ids but the id itself is what we compare).
  useEffect(() => {
    if (resolvedId && resolvedId !== activeBrainId) setActiveBrainId(resolvedId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resolvedId]);

  const resolvedBrain = brains.find((b) => b.id === resolvedId);
  return { resolvedId, resolvedBrain, brains, isLoading, isError };
}
