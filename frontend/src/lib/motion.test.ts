import { describe, expect, it } from "vitest";
import {
  springModal,
  springDrawer,
  springSwitch,
  springUnderline,
} from "./motion";

/**
 * The 4 bespoke springs the design's `ui.tsx` used — recovered as NAMED constants so
 * the reworked app moves with the same physics instead of collapsing to one generic
 * spring + flat CSS durations. Values are copied VERBATIM from the design (fidelity):
 *   modal 380/30 (ui.tsx:87) · drawer 360/34 (ui.tsx:123) ·
 *   switch 500/34 (ui.tsx:199) · segmented-underline 400/32 (ui.tsx:181).
 */
describe("motion springs — recovered prototype physics", () => {
  it.each([
    ["springModal", springModal, 380, 30],
    ["springDrawer", springDrawer, 360, 34],
    ["springSwitch", springSwitch, 500, 34],
    ["springUnderline", springUnderline, 400, 32],
  ] as const)("%s is a spring with the prototype's stiffness/damping", (_name, s, stiffness, damping) => {
    expect(s.type).toBe("spring");
    expect(s.stiffness).toBe(stiffness);
    expect(s.damping).toBe(damping);
  });
});
