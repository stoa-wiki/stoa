import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TooltipProvider } from "@/components/ui/tooltip";
import { HoverPeek } from "@/views/wiki/HoverPeek";

// HoverPeek: a universal, presentational hover/focus preview. Given a concept's minimal
// facts (type + one-line summary + counts), it reveals a calm peek card WITHOUT navigating; a click
// on the wrapped element still does whatever that element does. Reuses the shadcn Tooltip primitive
// (hover + keyboard-focus accessible), exactly like the CitationPeek. No data fetching inside.

describe("HoverPeek", () => {
  it("shows the preview (type + summary + counts) on hover, without navigating", async () => {
    render(
      <TooltipProvider>
        <HoverPeek
          concept={{ name: "CRDT", type: "Concept", summary: "conflict-free merge", sourceCount: 3, claimCount: 12, linkCount: 5 }}
        >
          <button>CRDT</button>
        </HoverPeek>
      </TooltipProvider>,
    );
    await userEvent.hover(screen.getByText("CRDT"));
    expect(await screen.findByText(/conflict-free merge/)).toBeInTheDocument();
    expect(screen.getByText(/3 sources/i)).toBeInTheDocument();
  });

  it("does not swallow the wrapped element's click", async () => {
    const onClick = vi.fn();
    render(
      <TooltipProvider>
        <HoverPeek concept={{ name: "X", type: "Concept" }}>
          <button onClick={onClick}>X</button>
        </HoverPeek>
      </TooltipProvider>,
    );
    await userEvent.click(screen.getByText("X"));
    expect(onClick).toHaveBeenCalled();
  });

  it("renders gracefully with only a name + type (no summary, no counts)", async () => {
    render(
      <TooltipProvider>
        <HoverPeek concept={{ name: "Atlas", type: "project" }}>
          <button>Atlas</button>
        </HoverPeek>
      </TooltipProvider>,
    );
    await userEvent.hover(screen.getByText("Atlas"));
    // The peek opens (its type label renders) even with nothing but a name + type.
    expect(await screen.findByText(/Project/)).toBeInTheDocument();
  });
});
