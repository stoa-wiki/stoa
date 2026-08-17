import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { Badge, badgeVariants } from "./badge";

/**
 * Soft-tint status chips — the design's `.chip-ok` / `.chip-warn` / `.chip-accent`
 * (styles.css:276-279): a soft translucent tint fill with the matching saturated color as
 * text. The port's Badge had no such variants. Each new variant is driven ONLY by existing
 * design-system tokens (no new/invented color): success→--success(-soft), warn→--warn(-soft),
 * info→--info, softAccent→--primary(-soft). jsdom can't resolve Tailwind→computed color, so
 * we assert the token-bearing utility classes are present.
 */
describe("Badge — soft-tint status variants", () => {
  it.each([
    ["success", ["bg-success-soft", "text-success"]],
    ["warn", ["bg-warn-soft", "text-warn"]],
    ["info", ["text-info"]],
    ["softAccent", ["bg-primary-soft", "text-primary"]],
  ] as const)("%s variant is driven by its design-system token(s)", (variant, tokens) => {
    const cls = badgeVariants({ variant });
    for (const t of tokens) expect(cls).toContain(t);
  });

  it("renders a success chip with a data-variant hook", () => {
    const { getByText } = render(<Badge variant="success">Saved</Badge>);
    const el = getByText("Saved");
    expect(el.getAttribute("data-variant")).toBe("success");
    expect(el.className).toContain("bg-success-soft");
  });

  it("keeps the existing variants (no regression)", () => {
    expect(badgeVariants({ variant: "default" })).toContain("bg-primary");
    expect(badgeVariants({ variant: "destructive" })).toContain("bg-destructive");
    expect(badgeVariants({ variant: "outline" })).toContain("text-foreground");
  });
});
