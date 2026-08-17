import { useCallback, useState } from "react";
import { motion } from "motion/react";
import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { ease } from "@/lib/motion";
import { cn } from "@/lib/utils";
import { ThreadsList } from "./ThreadsList";

// Device-local UI preference: is the desktop history rail collapsed? Persisted in localStorage so the
// choice sticks across visits on THIS device. Purely a per-device layout preference (not cross-device
// like onboarding), so localStorage-only is correct — no server round-trip. Resilient: a blocked /
// throwing localStorage degrades to "expanded" (the default), never a crash.
const LS_KEY = "stoa.chatHistoryCollapsed";

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(LS_KEY) === "true";
  } catch {
    return false;
  }
}

/** Collapsed-state for the docked rail, mirrored into localStorage on every change. */
export function useChatHistoryCollapsed(): [boolean, (v: boolean) => void] {
  const [collapsed, setCollapsedState] = useState(readCollapsed);
  const setCollapsed = useCallback((v: boolean) => {
    setCollapsedState(v);
    try {
      localStorage.setItem(LS_KEY, String(v));
    } catch {
      /* localStorage unavailable — the in-memory state still drives this session. */
    }
  }, []);
  return [collapsed, setCollapsed];
}

const RAIL_W = 272;
const RAIL_COLLAPSED_W = 48;

/**
 * The PERSISTENT docked chat-history rail — the DESKTOP (≥ `lg`) presentation of the history,
 * always visible beside the chat column on the Interact page (mirrors the Wiki's docked-rail idiom).
 * Below `lg` it's hidden (`lg:flex`); the mobile `Sheet` drawer takes over there (no room for a 272px
 * rail beside a ~360px chat). It renders the SAME shared `ThreadsList` the drawer does — no forked
 * logic.
 *
 * Collapsible: a slim chevron toggle collapses the rail to a thin strip (a single "expand" affordance),
 * for users who want maximum chat width. The collapsed boolean persists in localStorage and the width
 * animates open/close (`ease`, ~180ms) — reduced-motion-safe via the global MotionConfig (width is a
 * layout value, so it snaps to its target for reduced-motion users).
 *
 * Accessibility: a labelled `<nav aria-label="Chat history">` region; the toggle is labelled
 * ("Collapse chat history" / "Expand chat history") with `aria-expanded`; the list rows + delete stay
 * keyboard-reachable (the rail is always in the flow — never a focus trap).
 */
export function ChatHistoryRail({
  brainId, activeConversationId, onSelect, onNewChat, collapsed, onCollapsedChange,
}: {
  brainId: string;
  activeConversationId: string | null;
  onSelect: (conversationId: string) => void;
  onNewChat: () => void;
  collapsed: boolean;
  onCollapsedChange: (v: boolean) => void;
}) {
  return (
    <motion.nav
      aria-label="Chat history"
      data-testid="chat-history-rail"
      // Hidden below lg (the drawer covers mobile); the always-visible left column at lg+.
      className="hidden min-h-0 shrink-0 flex-col overflow-hidden border-r border-border bg-card/30 lg:flex"
      initial={false}
      animate={{ width: collapsed ? RAIL_COLLAPSED_W : RAIL_W }}
      transition={ease}
    >
      {collapsed ? (
        // Collapsed → a thin strip with a single reopen affordance.
        <div className="flex justify-center pt-3">
          <button
            type="button"
            aria-label="Expand chat history"
            aria-expanded={false}
            title="Expand chat history"
            onClick={() => onCollapsedChange(false)}
            className="grid size-8 place-items-center rounded-[var(--radius-sm)] text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
          >
            <PanelLeftOpen className="size-4" aria-hidden />
          </button>
        </div>
      ) : (
        <>
          <div className="flex items-center justify-between border-b border-border px-3 py-3">
            {/* min-w-0 so the label truncates instead of forcing the rail wider than its animated
                width mid-collapse. */}
            <span className="key-label min-w-0 truncate">Chat history</span>
            <button
              type="button"
              aria-label="Collapse chat history"
              aria-expanded={true}
              title="Collapse chat history"
              onClick={() => onCollapsedChange(true)}
              className={cn(
                "grid size-7 shrink-0 place-items-center rounded-[var(--radius-sm)] text-muted-foreground",
                "transition-colors hover:bg-surface-hover hover:text-foreground",
                "focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
              )}
            >
              <PanelLeftClose className="size-4" aria-hidden />
            </button>
          </div>
          <ThreadsList
            brainId={brainId}
            activeConversationId={activeConversationId}
            onSelect={onSelect}
            onNewChat={onNewChat}
          />
        </>
      )}
    </motion.nav>
  );
}
