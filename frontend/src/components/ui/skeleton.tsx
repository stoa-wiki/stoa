import { cn } from "@/lib/utils"

function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
      // `skeleton-shimmer` = the design's moving gradient sweep (index.css), not the flat
      // opacity `animate-pulse` — loading placeholders read as light passing over paper.
      className={cn("skeleton-shimmer rounded-md", className)}
      {...props}
    />
  )
}

export { Skeleton }
