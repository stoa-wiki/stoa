import { useState } from "react";
import { Link } from "react-router-dom";
import { Command as CommandIcon, Plug, Settings as SettingsIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Wordmark } from "@/components/patterns/Wordmark";
import { ThemeToggle } from "@/theme";
import { SettingsDrawer } from "./SettingsDrawer";
import { BrainSwitcher } from "./BrainSwitcher";
import { useResolvedBrain } from "@/hooks/useResolvedBrain";
import { useNavLinks } from "@/hooks/useNavLinks";

/**
 * The single global top bar (top-bar-only nav — no sidebar, per the design). Left: the wordmark
 * → Home, and a brain-switcher crumb. The crumb PERSISTS EVERYWHERE — not only
 * inside `/brains/:id`, but on the homepage + Connect — resolving the active brain via
 * `useResolvedBrain` (path → context → most-used → first). The workspace tabs themselves are NOT
 * here anymore: they moved into the ONE shared `BrainTabStrip` the AppShell renders
 * directly below this bar, so the tabs sit in a single consistent place on every screen (they used
 * to jump between an inline top-bar spot off-workspace and a below-navbar strip in-workspace).
 * Right: ⌘K search, Connect, theme toggle, and Settings (models/providers/PATs drawer).
 */
export function Topbar({ onOpenPalette }: { onOpenPalette: () => void }) {
  const { resolvedId } = useResolvedBrain();
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Optional operator-configured extra links (empty by default → byte-identical). Config-driven:
  // the destinations come from /instance, never hardcoded here.
  const navLinks = useNavLinks();

  return (
    <>
      <header className="sticky top-0 z-40 flex h-14 items-center justify-between gap-3 border-b border-border bg-background/80 px-4 backdrop-blur-md">
        <div className="flex min-w-0 items-center gap-3">
          <Link to="/" aria-label="Home" className="flex shrink-0 rounded-md focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50">
            <Wordmark size={22} />
          </Link>
          {/* The brain crumb persists app-wide whenever a brain is resolvable. */}
          {resolvedId && (
            <>
              <span className="text-muted-foreground/40" aria-hidden>/</span>
              <BrainSwitcher activeBrainId={resolvedId} />
            </>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          {/* Mobile shell: below `sm` the right cluster collapses so it never crushes the
              left brain-crumb at 360px. Search drops its "Search" label + the ⌘K kbd (meaningless
              on touch) → icon-only; Connect drops its text → icon-only (aria-label keeps it named).
              At `sm:` and up everything renders exactly as before (desktop byte-identical). */}
          <Button
            variant="outline"
            size="sm"
            onClick={onOpenPalette}
            aria-label="Open command palette"
            className="gap-1.5 text-muted-foreground"
          >
            <CommandIcon className="size-3.5" aria-hidden />
            <span className="hidden text-xs sm:inline">Search</span>
            <kbd className="kbd ml-0.5 hidden sm:inline">⌘K</kbd>
          </Button>
          <Button variant="ghost" size="sm" asChild aria-label="Connect" title="Connect a client">
            <Link to="/connect">
              <Plug className="size-4" aria-hidden /> <span className="hidden sm:inline">Connect</span>
            </Link>
          </Button>
          {/* Operator-configured extra links (config-driven; empty by default → nothing rendered, so
              the bar is byte-identical for a default deployment). Plain <a href> because a destination
              may be a different app/origin (full navigation), not an in-SPA route. */}
          {navLinks.map((link) => (
            <Button key={`${link.label}:${link.href}`} variant="ghost" size="sm" asChild>
              <a href={link.href}>{link.label}</a>
            </Button>
          ))}
          <ThemeToggle />
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setSettingsOpen(true)}
            aria-label="Settings"
            title="Settings — models & providers"
          >
            <SettingsIcon className="size-4" aria-hidden />
          </Button>
        </div>
      </header>
      <SettingsDrawer open={settingsOpen} onOpenChange={setSettingsOpen} />
    </>
  );
}
