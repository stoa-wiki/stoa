import * as React from "react";
import { cn } from "@/lib/utils";

/** Vertical/horizontal spacing scale, mirroring Cloudscape's SpaceBetween sizes
 *  so view migrations stay 1:1. */
export type GapSize = "xxs" | "xs" | "s" | "m" | "l" | "xl";

const VERTICAL: Record<GapSize, string> = {
  xxs: "gap-y-1",
  xs: "gap-y-2",
  s: "gap-y-3",
  m: "gap-y-4",
  l: "gap-y-6",
  xl: "gap-y-8",
};

const HORIZONTAL: Record<GapSize, string> = {
  xxs: "gap-x-1",
  xs: "gap-x-2",
  s: "gap-x-3",
  m: "gap-x-4",
  l: "gap-x-6",
  xl: "gap-x-8",
};

/** A vertical flex stack with a consistent gap. Replaces <SpaceBetween size>. */
export function Stack({
  size = "m",
  className,
  ...props
}: React.ComponentProps<"div"> & { size?: GapSize }) {
  return <div className={cn("flex flex-col", VERTICAL[size], className)} {...props} />;
}

/** A horizontal flex row with a consistent gap. Replaces
 *  <SpaceBetween direction="horizontal">. Wraps by default and aligns items
 *  centered, which matches how Cloudscape laid out action rows. */
export function Row({
  size = "s",
  className,
  ...props
}: React.ComponentProps<"div"> & { size?: GapSize }) {
  return (
    <div
      className={cn("flex flex-row flex-wrap items-center", HORIZONTAL[size], className)}
      {...props}
    />
  );
}
