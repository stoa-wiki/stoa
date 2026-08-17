import { describe, it, expect } from "vitest";
import { graphClickAction, mobileGraphConfig } from "./KnowledgeGraph";

// The design's graph click model: click the CENTER (focused) node → open its page;
// click a NEIGHBOR → re-center on it. This pure decision is the interaction contract; the drag/
// pan/zoom behavior is exercised live via Playwright + Vitest can't drive the xyflow canvas.
describe("graphClickAction — prototype click model", () => {
  it("clicking the current center opens its page", () => {
    expect(graphClickAction("a", "a")).toBe("open");
  });

  it("clicking a neighbor re-centers on it (never opens, never navigates away mid-explore)", () => {
    expect(graphClickAction("b", "a")).toBe("recenter");
  });

  it("before anything is focused, a click re-centers (expands the neighborhood first)", () => {
    expect(graphClickAction("a", null)).toBe("recenter");
  });
});

// On a phone the graph is a SIMPLIFIED view/pan/fit-view experience. `mobileGraphConfig`
// is the pure contract for the touch-vs-desktop React Flow tuning; the live pan/pinch behavior is
// exercised via Playwright. The load-bearing invariant is that a FINE pointer (desktop) resolves to
// EXACTLY the original behavior, so desktop stays visually + behaviorally identical.
describe("mobileGraphConfig — touch vs desktop tuning", () => {
  it("on a fine pointer (desktop) is byte-identical to the original behavior", () => {
    expect(mobileGraphConfig(false)).toEqual({
      preventScrolling: true, // desktop canvas still owns the wheel
      minZoom: undefined, // React Flow default (0.5)
      fitPadding: 0.18, // the original fitView padding
      enlargeControls: false, // library-default Controls size
    });
  });

  it("on a coarse pointer (touch) relaxes scroll capture, widens the zoom floor, and enlarges tap targets", () => {
    const m = mobileGraphConfig(true);
    // Don't swallow the page scroll → the user is never trapped inside the canvas.
    expect(m.preventScrolling).toBe(false);
    // A lower zoom floor than React Flow's 0.5 default so fitView can frame the wide LR layout at 360px.
    expect(m.minZoom).toBeLessThan(0.5);
    // Tighter padding so the wide graph frames larger on a narrow screen.
    expect(m.fitPadding).toBeLessThan(0.18);
    // Signals the ≥44px tap-target style should be injected for the zoom buttons.
    expect(m.enlargeControls).toBe(true);
  });
});
