import { describe, expect, it, beforeEach, afterEach, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { Toaster, toast, __resetToasts, __getToasts } from "./toast";

/**
 * The toast primitive — a store-driven bottom-right stack (ported from the design's
 * `Toasts` + `store.toast()`, ui.tsx:208). `toast(text, tone)` pushes from anywhere (a
 * module store, so no provider wiring needed); `<Toaster />` renders the live stack and each
 * toast auto-dismisses after a timeout. Tones: ok (default) / info / warn / danger.
 */
describe("toast primitive", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    __resetToasts();
  });
  afterEach(() => {
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
  });

  it("renders a toast pushed via toast() into the Toaster", () => {
    render(<Toaster />);
    act(() => {
      toast("Saved to your brain");
    });
    expect(screen.getByText("Saved to your brain")).toBeInTheDocument();
  });

  it("auto-dismisses (removes from the store) after the timeout", () => {
    render(<Toaster />);
    act(() => {
      toast("Transient", "info");
    });
    expect(screen.getByText("Transient")).toBeInTheDocument();
    expect(__getToasts()).toHaveLength(1);
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    // The store drops it (the DOM node then exits via AnimatePresence's exit animation).
    expect(__getToasts()).toHaveLength(0);
  });

  it("exposes the live region for accessibility", () => {
    render(<Toaster />);
    act(() => {
      toast("Announced");
    });
    const region = screen.getByRole("status");
    expect(region).toHaveAttribute("aria-live", "polite");
  });

  it("supports a danger tone", () => {
    render(<Toaster />);
    act(() => {
      toast("Ingest failed", "danger");
    });
    expect(screen.getByText("Ingest failed")).toBeInTheDocument();
  });
});
