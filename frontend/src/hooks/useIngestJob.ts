import { useQuery } from "@tanstack/react-query";
import { getIngestJob } from "../api/client";
import type { IngestJob } from "../api/types";

/** Statuses at which a job is finished and polling should stop. Anything else
 *  (pending/running/retrying) is in-flight and keeps the ~1s poll alive. */
export const TERMINAL = new Set<string>(["done", "error"]);

/** Poll an ingest/commit/reanalyze job ~1s until it reaches a terminal state.
 *  Pass null when no job is active to disable polling. */
export function useIngestJob(jobId: string | null) {
  return useQuery<IngestJob>({
    queryKey: ["ingest-job", jobId],
    queryFn: () => getIngestJob(jobId!),
    enabled: !!jobId,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status && TERMINAL.has(status) ? false : 1000;
    },
  });
}
