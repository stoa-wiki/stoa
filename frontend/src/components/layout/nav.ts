import { Home, Plug, type LucideIcon } from "lucide-react";

export interface NavItem {
  to: string;
  label: string;
  description: string;
  icon: LucideIcon;
}

/** Global (non-brain) destinations — the top-bar-only IA (the design removes the sidebar).
 *  Per-brain surfaces (Interact/Ingest/Wiki/Settings) live as tabs inside the brain workspace, so
 *  they're NOT global nav; this list is just the always-reachable jumps the ⌘K palette offers. */
export const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Home", description: "Your brains", icon: Home },
  { to: "/connect", label: "Connect", description: "Use stoa from your favorite agent", icon: Plug },
];

/** The default landing route — the chat-first Home (was the /brains browser). */
export const DEFAULT_ROUTE = "/";

/** Look up the nav item whose route matches a pathname (prefix match so nested routes resolve). */
export function navItemForPath(pathname: string): NavItem | undefined {
  // Home matches only the exact root; other items prefix-match their section.
  return NAV_ITEMS.find((item) =>
    item.to === "/" ? pathname === "/" : pathname === item.to || pathname.startsWith(item.to + "/"),
  );
}
