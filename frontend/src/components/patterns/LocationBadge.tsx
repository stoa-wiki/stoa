import { Cloud, HardDrive, Server } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * The honest "where your data lives" badge — a load-bearing brand truth stoa NEVER
 * auto-detects (it's driven by an explicit instance edition flag). Ported from the
 * design's `.loc-*` classes onto the design-system location tokens:
 *   - local       → on your machine (docker compose up). Terracotta (--loc-local).
 *   - self-hosted → you deployed it to your own server/cloud. Still yours, NOT managed. Neutral.
 *   - managed     → WE host it (the hosted edition), synced across devices. Verdigris (--loc-remote).
 * "Managed" is reserved strictly for the hosted edition; a brain in your own cloud reads
 * "Self-hosted", never "Managed".
 */
export type HostingLocation = "local" | "self-hosted" | "managed";

const META: Record<
  HostingLocation,
  { label: string; Icon: typeof HardDrive; className: string }
> = {
  local: {
    label: "Local",
    Icon: HardDrive,
    className: "bg-loc-local/12 text-loc-local",
  },
  "self-hosted": {
    label: "Self-hosted",
    Icon: Server,
    className: "bg-secondary text-loc-self border-line-strong",
  },
  managed: {
    label: "Managed",
    Icon: Cloud,
    className: "bg-loc-remote/12 text-loc-remote",
  },
};

export function LocationBadge({
  location,
  size = "md",
  className,
}: {
  location: HostingLocation;
  size?: "sm" | "md";
  className?: string;
}) {
  const m = META[location];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-transparent font-semibold",
        size === "sm" ? "h-[18px] px-2 text-[10px]" : "h-5 px-2.5 text-[10.5px]",
        m.className,
        className,
      )}
    >
      <m.Icon className={size === "sm" ? "size-2.5" : "size-3"} aria-hidden />
      {m.label}
    </span>
  );
}
