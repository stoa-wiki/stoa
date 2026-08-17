import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { ThreadsList } from "./ThreadsList";

// `formatWhen` moved into ThreadsList (its one consumer now). Re-exported here so any older import of
// it keeps working, without a second copy of the logic.
export { formatWhen } from "./ThreadsList";

/**
 * The threads-history DRAWER — the MOBILE (< `lg`) presentation of the chat history, a left
 * `Sheet` opened by the Interact page's "History" button. On desktop the history is a persistent
 * docked rail instead (see InteractTab), so this drawer is the small-screen path where a 264px rail
 * can't fit beside a ~360px chat column.
 *
 * It's a thin wrapper: the Sheet chrome + a shared `ThreadsList` body (the same component the docked
 * rail renders). It forks NO logic — the query, rows, active-highlight, delete-confirm, new-chat, and
 * microanimations all live in `ThreadsList`. Selection/new-chat self-close the sheet via
 * `onNavigate`, so the user lands straight on the chat surface.
 */
export function ThreadsSidebar({
  brainId, open, onOpenChange, activeConversationId, onSelect, onNewChat,
}: {
  brainId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  activeConversationId: string | null;
  onSelect: (conversationId: string) => void;
  onNewChat: () => void;
}) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="left" className="gap-0 p-0">
        <SheetHeader className="border-b border-border px-5 py-4">
          <SheetTitle className="text-[15px]">Chat history</SheetTitle>
        </SheetHeader>

        {/* The SAME list the docked rail renders — passing onNavigate so a choice self-closes the
            drawer (the desktop rail has nothing to close, so it omits it). */}
        <ThreadsList
          brainId={brainId}
          activeConversationId={activeConversationId}
          onSelect={onSelect}
          onNewChat={onNewChat}
          onNavigate={() => onOpenChange(false)}
        />
      </SheetContent>
    </Sheet>
  );
}
