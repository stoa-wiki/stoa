import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { Card } from "./card";

/**
 * The default Card must read as LIT MATERIAL, not a flat fill — the design's `.card`
 * carries `box-shadow: inset 0 1px 0 var(--edge-hi), var(--shadow-sm)` on EVERY card
 * (styles.css:173-179). The port's flat `shadow-sm` lost the top-edge highlight, so cards
 * app-wide looked flat. We bake the combined lit shadow (edge-highlight + drop) into the
 * default Card via the `.card-lit` component utility.
 *
 * jsdom can't resolve Tailwind → computed box-shadow, so this locks the CLASS that carries
 * the combined shadow (a single box-shadow declaration, no conflicting `shadow-sm`).
 */
describe("Card — lit-material by default", () => {
  it("the default Card carries the combined edge-highlight + shadow (card-lit), not a flat shadow-sm", () => {
    const { getByTestId } = render(<Card data-testid="card">body</Card>);
    const el = getByTestId("card");
    expect(el.className).toContain("card-lit");
    // The old flat drop-only shadow must be gone (it would override the inset edge highlight).
    expect(el.className).not.toContain("shadow-sm");
  });

  it("still forwards custom classes", () => {
    const { getByTestId } = render(<Card data-testid="card" className="max-w-sm" />);
    expect(getByTestId("card").className).toContain("max-w-sm");
  });
});
