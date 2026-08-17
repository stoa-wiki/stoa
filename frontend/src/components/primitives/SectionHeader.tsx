import * as React from "react";
import { cn } from "@/lib/utils";

type Level = "h1" | "h2" | "h3";

const TITLE_CLASS: Record<Level, string> = {
  h1: "text-2xl font-semibold tracking-tight",
  h2: "text-lg font-semibold tracking-tight",
  h3: "text-sm font-semibold tracking-tight text-muted-foreground",
};

/** A heading with an optional description and a right-aligned actions slot.
 *  Replaces Cloudscape's <Header variant description actions>. */
export function SectionHeader({
  variant = "h2",
  description,
  actions,
  className,
  children,
}: {
  variant?: Level;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
  children: React.ReactNode;
}) {
  const Tag = variant;
  return (
    <div className={cn("flex flex-wrap items-start justify-between gap-3", className)}>
      <div className="space-y-1">
        <Tag className={TITLE_CLASS[variant]}>{children}</Tag>
        {description && <p className="text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}
