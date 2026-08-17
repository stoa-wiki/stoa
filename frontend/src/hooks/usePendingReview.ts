import { useQuery } from "@tanstack/react-query";
import { listAwaitingReview } from "../api/client";

/**
 * How many sources are analyzed-but-not-yet-saved for a brain (🟡 the "N awaiting review" nudge).
 * Derived from the existing `GET /brains/:id/awaiting-review` endpoint — no new backend. Polls
 * gently (every 8s) so an MCP-initiated analyze that lands while you're on the Interact tab surfaces
 * without a manual refresh. Fails safe to 0 (never blocks the tab on an error).
 */
export function usePendingReviewCount(brainId: string | null): number {
  const { data = [] } = useQuery({
    queryKey: ["awaiting-review", brainId],
    queryFn: () => listAwaitingReview(brainId!),
    enabled: !!brainId,
    refetchInterval: 8000,
  });
  return data.length;
}
