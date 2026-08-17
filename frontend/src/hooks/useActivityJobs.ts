import { useQuery } from "@tanstack/react-query";
import { listIngestJobs } from "../api/client";
import type { IngestJob } from "../api/types";

const ACTIVE = new Set(["pending", "running", "retrying"]);

/** Poll a brain's recent ingest jobs. Polls fast (2s) while any job is active, slow (15s) while
 *  the list is empty to catch newly-dispatched jobs, and stops once all jobs are terminal
 *  (a Retry/new ingest invalidates the query to resume). Pass null to disable.
 *
 *  `boost`: right after the user hits Analyze the async runner may not have inserted the
 *  ingest_jobs row yet, so `listIngestJobs` briefly returns [] — which would otherwise drop us to
 *  the 15s slow-poll and leave the user staring at nothing for up to 15s. While `boost` is true we
 *  poll fast (1.5s) even on an empty list, so the real analyzing row appears within ~1–2s. */
export function useActivityJobs(brainId: string | null, boost = false) {
  return useQuery<IngestJob[]>({
    queryKey: ["ingest-jobs", brainId],
    queryFn: () => listIngestJobs(brainId!),
    enabled: !!brainId,
    refetchInterval: (query) => {
      const jobs = query.state.data ?? [];
      if (jobs.some((j) => ACTIVE.has(j.status))) return 2000;   // active → poll fast
      if (jobs.length === 0) return boost ? 1500 : 15000;        // empty → fast while boosting, else slow
      return false;                                              // stable terminal list → stop until invalidated
    },
  });
}
