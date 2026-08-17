import * as React from "react";
import { CheckCircle2, Circle, Loader2, CircleAlert } from "lucide-react";
import { cn } from "@/lib/utils";

export type StatusType = "success" | "in-progress" | "pending" | "error";

const CONFIG: Record<StatusType, { icon: typeof Circle; className: string; spin?: boolean }> = {
  success: { icon: CheckCircle2, className: "text-success" },
  "in-progress": { icon: Loader2, className: "text-primary", spin: true },
  pending: { icon: Circle, className: "text-muted-foreground/50" },
  error: { icon: CircleAlert, className: "text-destructive" },
};

/** Icon + label status line. Replaces Cloudscape's <StatusIndicator type>.
 *  The label is rendered verbatim as a text node. */
export function StatusBadge({
  type,
  children,
  className,
}: {
  type: StatusType;
  children: React.ReactNode;
  className?: string;
}) {
  const { icon: Icon, className: tone, spin } = CONFIG[type];
  return (
    <span className={cn("inline-flex items-center gap-2 text-sm", className)}>
      <Icon className={cn("size-4 shrink-0", tone, spin && "animate-spin")} aria-hidden />
      <span className={type === "pending" ? "text-muted-foreground" : undefined}>{children}</span>
    </span>
  );
}
