import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createElement } from "react";
import { Markdown, citationComponents } from "./Markdown";

/**
 * The shared markdown renderer. By default inline `[n]` citation markers are LITERAL text
 * (so raw-source views and chat-without-a-handler stay byte-identical). Passing `onCiteClick`
 * opts in: each `[n]` in prose becomes a clickable `.cite-marker` button that fires the number.
 * Code spans / fenced code blocks always stay literal.
 */
describe("Markdown", () => {
  it("without onCiteClick, [n] stays literal text (byte-identical, no buttons)", () => {
    const { container } = render(<Markdown>{"See [1] and [2]."}</Markdown>);
    expect(screen.queryByRole("button")).toBeNull();
    // react-markdown may split prose across text nodes, so assert on the container text.
    expect(container.textContent).toContain("See [1] and [2].");
  });

  it("with onCiteClick, [n] become buttons that fire the citation number", async () => {
    const onCite = vi.fn();
    render(<Markdown onCiteClick={onCite}>{"Alpha [1] beta [12]."}</Markdown>);
    const btns = screen.getAllByRole("button");
    expect(btns).toHaveLength(2);
    await userEvent.click(btns[1]);
    expect(onCite).toHaveBeenCalledWith(12); // multi-digit preserved
  });

  it("[n] inside a code span stays literal even with onCiteClick", () => {
    const onCite = vi.fn();
    const { container } = render(<Markdown onCiteClick={onCite}>{"Use `arr[1]` here."}</Markdown>);
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.querySelector("code")?.textContent).toContain("arr[1]");
  });

  it("[n] inside a fenced code block stays literal even with onCiteClick", () => {
    const onCite = vi.fn();
    const { container } = render(
      <Markdown onCiteClick={onCite}>{"```\ncode [1] here\n```"}</Markdown>,
    );
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain("code [1] here");
  });

  it("adjacent markers [1][2] both render as buttons", () => {
    const onCite = vi.fn();
    render(<Markdown onCiteClick={onCite}>{"Both [1][2] here."}</Markdown>);
    expect(screen.getAllByRole("button")).toHaveLength(2);
  });

  it("does not mangle real markdown links or emphasis around markers", async () => {
    const onCite = vi.fn();
    render(
      <Markdown onCiteClick={onCite}>
        {"See **bold** [1] and [a link](https://example.com) then [2]."}
      </Markdown>,
    );
    // both markers become buttons
    const btns = screen.getAllByRole("button");
    expect(btns).toHaveLength(2);
    // emphasis preserved
    expect(screen.getByText("bold").tagName).toBe("STRONG");
    // real link preserved & untouched (href intact)
    const link = screen.getByRole("link", { name: "a link" });
    expect(link).toHaveAttribute("href", "https://example.com");
    // clicking the first marker fires 1
    await userEvent.click(btns[0]);
    expect(onCite).toHaveBeenCalledWith(1);
  });

  it("transforms markers nested inside emphasis (e.g. **strong [1]**)", () => {
    const onCite = vi.fn();
    render(<Markdown onCiteClick={onCite}>{"A **strong [1]** claim."}</Markdown>);
    const btn = screen.getByRole("button");
    expect(btn.closest("strong")).not.toBeNull();
  });

  it("plain prose with no markers renders unchanged with onCiteClick set", () => {
    const onCite = vi.fn();
    const { container } = render(<Markdown onCiteClick={onCite}>{"Just some prose."}</Markdown>);
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.textContent).toContain("Just some prose.");
  });

  it("transforms markers inside list items AND table cells (li/td/th branches)", () => {
    const onCite = vi.fn();
    // List items go through real markdown → the `li` renderer.
    const { unmount } = render(
      <Markdown onCiteClick={onCite}>{"- first [1] item\n- second [2] item"}</Markdown>,
    );
    const liBtns = screen.getAllByRole("button");
    expect(liBtns).toHaveLength(2);
    expect(liBtns[0].closest("li")).not.toBeNull();
    unmount();

    // The shared Markdown has no `remark-gfm`, so a markdown table stays literal and never reaches
    // the `td`/`th` cell renderers. Exercise those branches directly via the exported factory so a
    // regression in the cell overrides can't slip through silently.
    const comps = citationComponents(onCite);
    const Td = comps.td!;
    const Th = comps.th!;
    render(
      <table>
        <thead>
          <tr>{createElement(Th, {}, "H [3]")}</tr>
        </thead>
        <tbody>
          <tr>{createElement(Td, {}, "cell [4]")}</tr>
        </tbody>
      </table>,
    );
    const th = screen.getByRole("button", { name: /source 3/i });
    const td = screen.getByRole("button", { name: /source 4/i });
    expect(th.closest("th")).not.toBeNull();
    expect(td.closest("td")).not.toBeNull();
  });
});
