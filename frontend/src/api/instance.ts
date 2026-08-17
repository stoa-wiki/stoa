import { request } from "./client";
import type { HostingLocation } from "@/components/patterns/LocationBadge";

// One operator-configured extra top-bar link (a plain label + href). Generic: the destination comes
// from instance config at runtime, never a hardcoded path in the app.
export interface NavLink {
  label: string;
  href: string;
}

// Hosting edition — the honest "where your data lives" signal the LocationBadge reads. It is an
// EXPLICIT instance-level flag (STOA_HOSTING_EDITION), NEVER auto-detected: the badge tells the truth
// only because an operator (or the hosted edition) set it. The three values line up 1:1 with
// LocationBadge's HostingLocation. A self-hosted deployment reads "self-hosted".
//
// `nav_links` is an OPTIONAL, operator-configured list of extra top-bar links surfaced read-only here
// (like the edition). Absent/empty by default, so a self-hoster's top bar is byte-identical.
export interface InstanceConfig {
  hosting_edition: HostingLocation;
  nav_links?: NavLink[];
}

export function getInstanceConfig(): Promise<InstanceConfig> {
  return request<InstanceConfig>("/instance", { method: "GET" });
}
