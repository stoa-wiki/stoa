import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Moon, Sparkles, Sun } from "lucide-react";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { BrainIcon } from "@/components/patterns/BrainIcon";
import { listBrains } from "@/api/client";
import { useTheme } from "@/theme";
import { useOnboardingControls } from "@/components/onboarding/OnboardingManager";
import { NAV_ITEMS } from "./nav";

/** ⌘K / Ctrl-K command palette. Navigation commands come from nav.ts (shared with the top bar);
 *  a "Jump to a brain" group lets you switch straight into any brain workspace. Open state is
 *  owned by AppShell (the topbar's ⌘K button also toggles it). */
export function CommandPalette({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const navigate = useNavigate();
  const { resolvedTheme, toggleTheme } = useTheme();
  const { openGuide, openTour } = useOnboardingControls();
  const { data: brains = [] } = useQuery({ queryKey: ["brains"], queryFn: listBrains });

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        onOpenChange(!open);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  const go = (to: string) => {
    onOpenChange(false);
    navigate(to);
  };

  const isDark = resolvedTheme === "dark";

  return (
    <CommandDialog open={open} onOpenChange={onOpenChange}>
      <CommandInput placeholder="Jump to a brain, or a page…" />
      <CommandList>
        <CommandEmpty>No results found.</CommandEmpty>
        <CommandGroup heading="Navigation">
          {NAV_ITEMS.map((item) => (
            <CommandItem key={item.to} value={item.label} onSelect={() => go(item.to)}>
              <item.icon className="size-4" aria-hidden />
              <span>{item.label}</span>
              <span className="ml-auto text-xs text-muted-foreground">{item.description}</span>
            </CommandItem>
          ))}
        </CommandGroup>
        {brains.length > 0 && (
          <CommandGroup heading="Jump to a brain">
            {brains.map((b) => (
              <CommandItem
                key={b.id}
                value={`brain ${b.name}`}
                onSelect={() => go(`/brains/${b.id}`)}
              >
                <BrainIcon seed={b.id} size={13} tile={20} />
                <span>{b.name}</span>
                {b.description && (
                  <span className="ml-auto truncate text-xs text-muted-foreground">{b.description}</span>
                )}
              </CommandItem>
            ))}
          </CommandGroup>
        )}
        <CommandGroup heading="Getting started">
          <CommandItem
            value="quick setup guided onboarding walkthrough"
            onSelect={() => { onOpenChange(false); openGuide(); }}
          >
            <Sparkles className="size-4" aria-hidden />
            <span>Quick setup</span>
            <span className="ml-auto text-xs text-muted-foreground">Guided walkthrough</span>
          </CommandItem>
          <CommandItem
            value="take the tour what is stoa welcome"
            onSelect={() => { onOpenChange(false); openTour(); }}
          >
            <Sparkles className="size-4" aria-hidden />
            <span>Take the tour</span>
            <span className="ml-auto text-xs text-muted-foreground">What is stoa</span>
          </CommandItem>
        </CommandGroup>
        <CommandGroup heading="Appearance">
          <CommandItem
            value="toggle theme dark light paper"
            onSelect={() => {
              onOpenChange(false);
              toggleTheme();
            }}
          >
            {isDark ? <Sun className="size-4" aria-hidden /> : <Moon className="size-4" aria-hidden />}
            <span>{isDark ? "Switch to Paper (light)" : "Switch to dark"}</span>
            <span className="ml-auto text-xs text-muted-foreground">Theme</span>
          </CommandItem>
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  );
}
