import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { Skeleton } from "./skeleton";

/**
 * The design `.skeleton` (styles.css:333-339) is a MOVING gradient sweep (`@keyframes
 * shimmer` across a `linear-gradient` background), not an opacity `animate-pulse`. We port
 * it via a `.skeleton-shimmer` utility so loading placeholders read as the design's warm
 * sweep. jsdom can't run the animation, so this locks the class + drops the old pulse.
 */
describe("Skeleton — shimmer sweep, not pulse", () => {
  it("uses the shimmer sweep utility, not animate-pulse", () => {
    const { getByTestId } = render(<Skeleton data-testid="sk" />);
    const el = getByTestId("sk");
    expect(el.className).toContain("skeleton-shimmer");
    expect(el.className).not.toContain("animate-pulse");
  });

  it("still forwards custom classes (sizing)", () => {
    const { getByTestId } = render(<Skeleton data-testid="sk" className="h-6 w-2/3" />);
    const el = getByTestId("sk");
    expect(el.className).toContain("h-6");
    expect(el.className).toContain("w-2/3");
  });
});
