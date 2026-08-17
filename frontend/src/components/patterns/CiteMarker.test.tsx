import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CiteMarker } from "./CiteMarker";

/**
 * The inline citation marker — the design's superscript terracotta `.cite-marker`
 * (styles.css:309-330). Renders inline in prose to point at a numbered source. It's a real
 * button when given `onSelect` (keyboard-focusable, click jumps to the source) and a plain
 * inline chip otherwise. The terracotta look lives in the `.cite-marker` CSS utility.
 */
describe("CiteMarker", () => {
  it("renders the citation number", () => {
    render(<CiteMarker n={3} />);
    expect(screen.getByText("3")).toBeInTheDocument();
  });

  it("carries the .cite-marker class (the terracotta inline look)", () => {
    const { container } = render(<CiteMarker n={1} />);
    expect(container.querySelector(".cite-marker")).not.toBeNull();
  });

  it("is a button and fires onSelect when interactive", async () => {
    const onSelect = vi.fn();
    render(<CiteMarker n={2} onSelect={onSelect} />);
    const el = screen.getByRole("button", { name: /source 2/i });
    await userEvent.click(el);
    expect(onSelect).toHaveBeenCalledWith(2);
  });

  it("is a non-interactive inline span when no onSelect is given", () => {
    render(<CiteMarker n={4} />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
