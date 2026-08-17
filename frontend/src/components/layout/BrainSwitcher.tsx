import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Check, ChevronsUpDown, Home, Plus } from "lucide-react";
import {
  Popover, PopoverContent, PopoverTrigger,
} from "@/components/ui/popover";
import { BrainIcon } from "@/components/patterns/BrainIcon";
import { LocationBadge } from "@/components/patterns/LocationBadge";
import { listBrains } from "@/api/client";
import { useHostingEdition } from "@/hooks/useHostingEdition";
import { useCreateBrain } from "@/components/brain/CreateBrainProvider";
import { recordBrainUse } from "@/hooks/useBrainUsage";
import { useState } from "react";

/** The top-bar brain switcher crumb — ported from the design's `BrainSwitcher`. Shows the active
 *  brain (icon · name · hosting badge) and a dropdown to jump between brains, spin up a new one, or
 *  go back to all brains. The hosting badge keeps "where your data lives" visible wherever a brain
 *  appears. Persists EVERYWHERE now: the Topbar renders it on the homepage + Connect too,
 *  resolving the active brain even off a `/brains/:id` route. */
export function BrainSwitcher({ activeBrainId }: { activeBrainId: string }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const edition = useHostingEdition();
  const { openCreateBrain } = useCreateBrain();
  const { data: brains = [] } = useQuery({ queryKey: ["brains"], queryFn: listBrains });
  const active = brains.find((b) => b.id === activeBrainId);
  const name = active?.name ?? "…";

  const openBrain = (id: string) => {
    setOpen(false);
    recordBrainUse(id);            // usage tracking — bump on every explicit open
    navigate(`/brains/${id}`);
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          aria-haspopup="menu"
          aria-label="Switch brain"
          className="flex min-w-0 items-center gap-2 rounded-[9px] border border-border px-2.5 py-1.5 text-foreground transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 data-[state=open]:bg-surface-hover"
        >
          <BrainIcon seed={activeBrainId} size={14} tile={22} />
          <span className="min-w-0 flex-1 truncate font-display text-[14.5px]">{name}</span>
          {/* The per-brain edition badge is a desktop affordance: on a phone the Topbar has no room,
              and under flex pressure this non-shrinking badge used to squeeze the brain NAME to 0px.
              Hide it below sm (the edition is still shown on Home's brain cards + Settings "Where it
              lives", so mobile loses no honesty); the name — what you navigate by — stays readable.
              shrink-0 on the icon + chevron so only the name flexes. Desktop (>=sm) byte-identical. */}
          <LocationBadge location={edition} size="sm" className="hidden shrink-0 sm:inline-flex" />
          <ChevronsUpDown className="size-3 shrink-0 text-muted-foreground" aria-hidden />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[300px] p-1.5">
        <div className="key-label px-2 pb-1 pt-1.5">Switch brain</div>
        {brains.map((b) => (
          <button
            key={b.id}
            role="menuitem"
            onClick={() => openBrain(b.id)}
            className="flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left transition-colors hover:bg-surface-hover data-[active=true]:bg-surface-hover"
            data-active={b.id === activeBrainId}
          >
            <BrainIcon seed={b.id} size={15} tile={26} />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[13.5px] font-medium">{b.name}</span>
              <span className="flex items-center gap-1.5">
                <LocationBadge location={edition} size="sm" />
              </span>
            </span>
            {b.id === activeBrainId && <Check className="size-4 text-primary" aria-hidden />}
          </button>
        ))}

        {/* "+ Create new" (dotted-line style) opens the shared create-brain popup. */}
        <button
          role="menuitem"
          onClick={() => {
            setOpen(false);
            openCreateBrain();
          }}
          className="mt-1 flex w-full items-center gap-2.5 rounded-lg border border-dashed border-line-strong px-2 py-2 text-left text-primary transition-colors hover:border-primary/60 hover:bg-primary-soft"
        >
          <span className="grid size-[26px] shrink-0 place-items-center rounded-md border border-dashed border-line-strong text-primary">
            <Plus className="size-3.5" aria-hidden />
          </span>
          <span className="text-[13px] font-medium">Create new brain</span>
        </button>

        <div className="my-1 h-px bg-border" />
        <button
          role="menuitem"
          onClick={() => {
            setOpen(false);
            navigate("/");
          }}
          className="flex w-full items-center gap-2.5 rounded-lg px-2 py-2 text-left text-ink-soft transition-colors hover:bg-surface-hover"
        >
          <Home className="size-4" aria-hidden />
          <span className="text-[13px]">All brains</span>
        </button>
      </PopoverContent>
    </Popover>
  );
}
