import { useQuery } from "@tanstack/react-query";
import { getInstanceConfig, type NavLink } from "../api/instance";

/**
 * Operator-configured extra top-bar links, read from the public /instance capability endpoint.
 *
 * EXPLICIT + config-driven (like the hosting edition): the engine hardcodes no destinations — an
 * operator (or an outer shell) sets them via config, and the top bar renders whatever comes back.
 * Resilience: while loading OR if the fetch errors, we return an EMPTY list, so the top bar renders
 * exactly as a default self-hoster's does (byte-identical) and never crashes over a missing config.
 * Shares the ["instance-config"] query with useHostingEdition (one fetch, cached 24h).
 */
export function useNavLinks(): NavLink[] {
  const { data } = useQuery({
    queryKey: ["instance-config"],
    queryFn: getInstanceConfig,
    staleTime: 24 * 60 * 60 * 1000,
    retry: false,
  });
  return data?.nav_links ?? [];
}
