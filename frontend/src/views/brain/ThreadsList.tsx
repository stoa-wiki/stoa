import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { Loader2, MessageSquarePlus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { listConversations, deleteConversation } from "@/api/client";
import { listContainer, listItem } from "@/lib/motion";
import type { Conversation } from "@/api/types";
import { cn } from "@/lib/utils";

/** A calm relative "when" for a thread's last activity (ISO → "today"/"3d ago"/date). Mirrors the
 *  Wiki's formatWhen so the app reads consistently. Empty/invalid → "". */
export function formatWhen(iso: string | null): string {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const days = Math.floor((Date.now() - then) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 7) return `${days}d ago`;
  if (days < 30) return `${Math.floor(days / 7)}w ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/**
 * The threads-history LIST body — the single source of truth for the brain's saved
 * conversations, rendered by BOTH presentations: the persistent docked rail on the Interact page
 * (desktop) and the `Sheet` drawer (mobile). Neither forks the query/rows/delete logic — they both
 * render THIS.
 *
 * It's a modern ChatGPT/Claude-style list: "New chat" pinned at the top, the caller's threads
 * newest-first (each with its title + a relative "when"), the active thread highlighted
 * (`aria-current`), and a per-thread delete (revealed on hover/focus, behind a confirm). Purely a
 * chrome/selection surface — it owns NO chat state:
 *   • `onSelect(id)` / `onNewChat()` hand the choice back to InteractTab (load the transcript / clear
 *     to a fresh thread).
 *   • `onNavigate?()` — the MOBILE drawer passes a close callback so a selection/new-chat self-closes
 *     the sheet (the user lands straight on the chat). The docked rail omits it (nothing to close).
 * Deleting the ACTIVE thread also resets InteractTab (via `onNewChat`) so the surface never points
 * at a gone conversation — but it does NOT close the drawer (matches the pre-dock behavior).
 *
 * Microanimations (tasteful, reduced-motion-safe via the global MotionConfig): rows stagger in with
 * the shared `listContainer`/`listItem` variants; a newly-created thread animates in (layout); the
 * active-row highlight transitions (`transition-colors`); a deleted row leaves with a fade + height
 * collapse (AnimatePresence exit).
 */
export function ThreadsList({
  brainId, activeConversationId, onSelect, onNewChat, onNavigate,
}: {
  brainId: string;
  activeConversationId: string | null;
  onSelect: (conversationId: string) => void;
  onNewChat: () => void;
  /** Optional close-after-choice hook — the mobile drawer passes it to self-close on select/new-chat. */
  onNavigate?: () => void;
}) {
  const qc = useQueryClient();
  // The thread pending delete-confirmation (null = no dialog open). Kept local so the confirm is a
  // lightweight, per-row gesture — nothing is deleted until the user confirms.
  const [pendingDelete, setPendingDelete] = useState<Conversation | null>(null);

  // Fetch whenever this list is mounted + we have a brain. The docked rail keeps it mounted (so the
  // history is always current on desktop); the Sheet only mounts this when open (Radix portals its
  // content on open), so a closed drawer still costs nothing. Both share the ["conversations", …]
  // key, so the two presentations read one cache.
  const { data: conversations = [], isLoading } = useQuery({
    queryKey: ["conversations", brainId],
    queryFn: () => listConversations(brainId),
    enabled: !!brainId,
  });

  const del = useMutation({
    mutationFn: (id: string) => deleteConversation(id),
    onSuccess: (_v, id) => {
      qc.invalidateQueries({ queryKey: ["conversations", brainId] });
      setPendingDelete(null);
      // If the deleted thread was the one on screen, reset the chat surface so it never points at a
      // gone conversation. (Deliberately the RAW onNewChat, not the navigate-wrapped one — a delete
      // shouldn't close the drawer.)
      if (id === activeConversationId) onNewChat();
    },
  });

  const select = (id: string) => {
    onSelect(id);
    onNavigate?.();
  };
  const newChat = () => {
    onNewChat();
    onNavigate?.();
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* New thread — the always-available "start fresh" action, pinned at the top like ChatGPT. */}
      <div className="px-3 pt-3 pb-2">
        <Button variant="outline" size="sm" className="w-full justify-start" onClick={newChat}>
          <MessageSquarePlus className="size-4" aria-hidden /> New chat
        </Button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {isLoading ? (
          <div className="flex justify-center py-10">
            <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden />
          </div>
        ) : conversations.length === 0 ? (
          <p className="px-3 py-10 text-center text-[13px] leading-relaxed text-muted-foreground">
            No conversations yet. Ask something and it’ll be saved here so you can pick it back up.
          </p>
        ) : (
          <motion.ul initial="hidden" animate="show" variants={listContainer} className="space-y-0.5">
            <AnimatePresence initial={false}>
              {conversations.map((c) => {
                const isActive = c.id === activeConversationId;
                const when = formatWhen(c.updated_at);
                return (
                  <motion.li
                    key={c.id}
                    layout
                    variants={listItem}
                    exit={{ opacity: 0, height: 0, marginTop: 0 }}
                    data-testid="thread-row"
                    aria-current={isActive ? "true" : undefined}
                    className={cn(
                      "group relative flex items-center overflow-hidden rounded-[var(--radius-sm)] transition-colors",
                      isActive ? "bg-primary-soft" : "hover:bg-surface-hover",
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => select(c.id)}
                      className="min-w-0 flex-1 rounded-[var(--radius-sm)] px-3 py-2 text-left focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
                    >
                      <span
                        className={cn(
                          "block truncate text-[13.5px]",
                          isActive ? "font-medium text-foreground" : "text-ink-soft",
                        )}
                        // The visible title doubles as the accessible label — kept truncated visually
                        // but readable in full via title=.
                        title={c.title}
                      >
                        {c.title || "Untitled"}
                      </span>
                      {when && <span className="mt-0.5 block text-[11px] text-muted-foreground">{when}</span>}
                    </button>
                    {/* Per-thread delete — revealed on hover/focus (kept in the tab order for a11y).
                        Labelled with the thread title so a screen-reader user knows WHICH thread. */}
                    <button
                      type="button"
                      aria-label={`Delete ${c.title || "Untitled"}`}
                      onClick={() => setPendingDelete(c)}
                      className="mr-1.5 grid size-7 shrink-0 place-items-center rounded-[var(--radius-sm)] text-muted-foreground opacity-0 transition-[opacity,color,background-color] hover:bg-destructive-soft hover:text-destructive focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 group-hover:opacity-100"
                    >
                      <Trash2 className="size-3.5" aria-hidden />
                    </button>
                  </motion.li>
                );
              })}
            </AnimatePresence>
          </motion.ul>
        )}
      </div>

      {/* Confirm before deleting a thread — a durable transcript is gone for good. Lightweight,
          matching the app's ConfirmDiscardDialog shape (destructive verb on the right). */}
      <Dialog open={!!pendingDelete} onOpenChange={(o) => { if (!o) setPendingDelete(null); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete this conversation?</DialogTitle>
            <DialogDescription>
              “{pendingDelete?.title || "Untitled"}” and its messages will be permanently deleted.
              This can’t be undone. Your brain’s knowledge is unaffected.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="secondary" onClick={() => setPendingDelete(null)}>Keep</Button>
            <Button
              variant="destructive"
              disabled={del.isPending}
              onClick={() => pendingDelete && del.mutate(pendingDelete.id)}
            >
              {del.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />} Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
