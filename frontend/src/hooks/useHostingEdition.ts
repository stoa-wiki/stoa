import { useQuery } from "@tanstack/react-query";
import { getInstanceConfig } from "../api/instance";
import type { HostingLocation } from "@/components/patterns/LocationBadge";

/**
 * The instance's hosting edition for the LocationBadge — local / self-hosted / managed.
 *
 * NEVER auto-detected: this is whatever the operator set via STOA_HOSTING_EDITION, read from the
 * public /instance capability endpoint. Resilience: while loading OR if the fetch
 * errors, we fall back to the honest **"self-hosted"** — a real deployment's safe default that never
 * over-claims "managed" and never crashes the badge. Cached (24h) since the edition is fixed per
 * boot; there's nothing to refetch.
 */
export function useHostingEdition(): HostingLocation {
  const { data } = useQuery({
    queryKey: ["instance-config"],
    queryFn: getInstanceConfig,
    staleTime: 24 * 60 * 60 * 1000,
    retry: false,
  });
  return data?.hosting_edition ?? "self-hosted";
}
