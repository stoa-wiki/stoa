import { useCallback, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getOnboarding, setOnboarding } from "@/api/client";

const LS_KEY = "stoa-onboarding-completed";

/**
 * Onboarding state — SERVER-SIDE source of truth, with localStorage as an optimistic cache only.
 *
 * Why server-side: the flag follows the user across devices/browsers/incognito, so a cache clear
 * never re-annoys them (the exact UX bug this targets; the localStorage-only approach fails it).
 * localStorage is read ONLY to avoid a flash of the tour before the server flag loads — it's never
 * authoritative. On mount we optimistically trust the cache, then reconcile to the server value; a
 * `complete()` writes the server AND the cache. Resilient: a blocked/throwing localStorage or a
 * failed GET never crashes — worst case the tour re-shows (safe), never a hard error.
 */
function readCache(): boolean {
  try {
    return localStorage.getItem(LS_KEY) === "1";
  } catch {
    return false;
  }
}
function writeCache(v: boolean) {
  try {
    if (v) localStorage.setItem(LS_KEY, "1");
    else localStorage.removeItem(LS_KEY);
  } catch {
    /* localStorage unavailable — fine; the server flag is the source of truth. */
  }
}

export function useOnboarding() {
  const qc = useQueryClient();
  // Optimistic: start from the cache so a returning user never flashes the tour while the GET runs.
  const [optimisticDone, setOptimisticDone] = useState(readCache);

  const query = useQuery({
    queryKey: ["onboarding"],
    queryFn: getOnboarding,
    staleTime: 5 * 60 * 1000,
    retry: false,
  });

  // Reconcile the cache to whatever the server actually says (the authority).
  const serverCompleted = query.data?.completed;
  useEffect(() => {
    if (serverCompleted !== undefined) {
      setOptimisticDone(serverCompleted);
      writeCache(serverCompleted);
    }
  }, [serverCompleted]);

  const mutate = useMutation({
    mutationFn: (completed: boolean) => setOnboarding(completed),
    onSuccess: (res) => {
      writeCache(res.completed);
      setOptimisticDone(res.completed);
      qc.setQueryData(["onboarding"], res);
    },
  });

  const complete = useCallback(() => {
    writeCache(true);
    setOptimisticDone(true);
    mutate.mutate(true);
  }, [mutate]);

  const reset = useCallback(() => {
    writeCache(false);
    setOptimisticDone(false);
    mutate.mutate(false);
  }, [mutate]);

  // "Has this user finished onboarding?" — the server value once loaded, else the optimistic cache.
  const completed = serverCompleted ?? optimisticDone;
  // We know the answer for sure once the server responds (or errored → treat as not-loading so the
  // tour can decide). Used to hold the first-run trigger until we're confident.
  const settled = query.isSuccess || query.isError;

  return { completed, settled, complete, reset, isLoading: query.isLoading };
}
