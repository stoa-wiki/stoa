import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { motion } from "motion/react";
import { Activity, BookOpen, Settings as Cog, Sparkles, Upload } from "lucide-react";
import { spring } from "@/lib/motion";
import { brainIdFromPath, useResolvedBrain } from "@/hooks/useResolvedBrain";
import { recordBrainUse } from "@/hooks/useBrainUsage";

// The ONE brain tab strip — Interact · Ingest · Wiki · Health · Settings — rendered in a SINGLE, consistent,
// industry-standard place: a secondary bar directly under the global top bar (nav consistency).
// Before this, the tabs lived in TWO different spots depending on context: inline in
// the Topbar when off the workspace (the old QUICK_TABS), but as a strip below the navbar inside
// `/brains/:id`. That contextual jump is exactly what the user flagged. Now the AppShell renders this
// strip below the Topbar whenever a brain is resolved (Home, Connect, and the workspace alike), so the
// tabs never move — same place, every screen.

export type BrainTab = "interact" | "ingest" | "wiki" | "health" | "settings";

export const BRAIN_TABS: { id: BrainTab; label: string; icon: typeof Sparkles }[] = [
  { id: "interact", label: "Interact", icon: Sparkles },
  { id: "ingest", label: "Ingest", icon: Upload },
  { id: "wiki", label: "Wiki", icon: BookOpen },
  // "Brain health": the maintenance review flow, promoted from a buried Settings section to its
  // own first-class tab — keeping a brain healthy is a recurring activity, not
  // a setting. Sits before Settings (content-facing tabs first, config last).
  { id: "health", label: "Health", icon: Activity },
  { id: "settings", label: "Settings", icon: Cog },
];

const VALID = new Set<string>(BRAIN_TABS.map((t) => t.id));

/**
 * Which tab is "current" for highlighting. Inside the workspace it's the `?tab=` param (default
 * interact; a stray `?upload=1` magic link means ingest). Off the workspace (Home/Connect) no tab is
 * active — nothing is highlighted until the user picks one.
 */
function currentTab(pathname: string, params: URLSearchParams): BrainTab | null {
  if (!brainIdFromPath(pathname)) return null;
  if (params.get("upload") === "1") return "ingest";
  // A concept deep-link or a source view is inherently the Wiki tab (no ?tab= on those routes) — so
  // detect the wiki-owned path segments BEFORE the ?tab fallback, else they'd wrongly read "interact".
  if (/\/wiki\/concepts\//.test(pathname) || /\/sources\//.test(pathname)) return "wiki";
  const t = params.get("tab");
  return VALID.has(t ?? "") ? (t as BrainTab) : "interact";
}

/**
 * The shared strip. Resolves the active brain (path → context → most-used → first) so it can render
 * app-wide. Clicking a tab navigates to `/brains/:id?tab=<tab>` — which the workspace reads to switch
 * tabs in place, and which pulls you INTO the workspace when clicked from Home/Connect. Renders
 * nothing when no brain is resolvable (e.g. a fresh account with zero brains) — no empty chrome.
 */
export function BrainTabStrip() {
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { resolvedId } = useResolvedBrain();
  if (!resolvedId) return null;

  const active = currentTab(pathname, params);
  const go = (tab: BrainTab) => {
    recordBrainUse(resolvedId);
    // Carry the active chat conversation (`?c=`) across tab switches so leaving Interact for another
    // tab and coming back restores the same conversation (matches the source-view round-trip restore).
    // A fresh brain / no active chat has no `c` → the URL is just `?tab=`, unchanged.
    const c = params.get("c");
    const qs = new URLSearchParams({ tab });
    if (c) qs.set("c", c);
    navigate(`/brains/${resolvedId}?${qs.toString()}`);
  };

  return (
    <div className="sticky top-14 z-30 border-b border-border bg-background/80 backdrop-blur-md">
      {/* Mobile shell: the 4-tab strip is ~320–360px wide, so at 360px it would clip. Make it
          horizontally scrollable (flex-nowrap + overflow-x-auto) with a hidden scrollbar so all four
          tabs stay swipe-reachable while the chrome stays clean. Desktop is unchanged: at ≥sm the row
          fits, there's nothing to scroll, and the hidden bar is a no-op. `py-3.5` keeps ~48px tap
          targets. `shrink-0` on each tab preserves label width instead of squeezing tabs to fit. */}
      <div className="flex flex-nowrap gap-0.5 overflow-x-auto px-4 scrollbar-none">
        {BRAIN_TABS.map((t) => {
          const on = active === t.id;
          return (
            <button
              key={t.id}
              onClick={() => go(t.id)}
              aria-current={on ? "page" : undefined}
              data-active={on}
              className="relative flex shrink-0 items-center gap-1.5 px-3.5 py-3.5 text-[13.5px] font-medium text-muted-foreground transition-colors hover:text-foreground data-[active=true]:text-foreground"
            >
              <t.icon className="size-3.5" aria-hidden /> {t.label}
              {on && (
                <motion.span
                  layoutId="brain-tab-underline"
                  transition={spring}
                  className="absolute inset-x-2 -bottom-px h-0.5 rounded bg-primary"
                />
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
