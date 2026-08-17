import { useState } from "react";
import { Outlet } from "react-router-dom";
import { Topbar } from "./Topbar";
import { BrainTabStrip } from "./BrainTabStrip";
import { CommandPalette } from "./CommandPalette";
import { OnboardingManager } from "@/components/onboarding/OnboardingManager";
import { CreateBrainProvider } from "@/components/brain/CreateBrainProvider";
import { Toaster } from "@/components/ui/toast";

/**
 * The application shell — TOP-BAR-ONLY (the design drops the sidebar; nav lives in the top bar +
 * the brain switcher + ⌘K). A sticky top bar, then — whenever a brain is resolved — the ONE shared
 * brain tab strip (Interact · Ingest · Wiki · Settings) directly beneath it, over a scrollable
 * content region. Rendering the strip HERE (not per-view) is the nav-consistency fix: the
 * tabs sit in a single, industry-standard place on every screen (Home, Connect, and the workspace),
 * instead of jumping between an inline top-bar spot and a below-navbar strip by context. Each view
 * owns its own max-width + padding (Home is a narrow reading column, the workspace is full-bleed), so
 * the shell adds no container. `OnboardingManager` wraps everything so the first-run tour/guide
 * can trigger + be re-opened (⌘K / Home) from anywhere in the app.
 */
export function AppShell() {
  const [paletteOpen, setPaletteOpen] = useState(false);

  return (
    <OnboardingManager>
      <CreateBrainProvider>
        <div className="relative flex min-h-screen flex-col">
          <Topbar onOpenPalette={() => setPaletteOpen(true)} />
          <BrainTabStrip />
          <main className="flex-1">
            <Outlet />
          </main>
          <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
          {/* The app-wide transient notification stack (fires via `toast()` from anywhere). */}
          <Toaster />
        </div>
      </CreateBrainProvider>
    </OnboardingManager>
  );
}
