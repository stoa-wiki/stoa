import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Composer } from "./Composer";

describe("Composer — typing-animation placeholder (surface 4)", () => {
  it("renders the animated placeholder OVERLAY when wired, empty, unfocused, and idle", () => {
    render(<Composer onSubmit={() => {}} placeholder="Ask Research…" />);
    // The overlay is present at rest (it seeds from the placeholder before the first char types),
    // and it is NOT the native placeholder attr.
    expect(screen.getByTestId("composer-typed-placeholder")).toBeInTheDocument();
    const box = screen.getByLabelText(/ask or add to your brain/i);
    expect(box).toHaveAttribute("placeholder", ""); // native placeholder suppressed under the overlay
  });

  it("clears/pauses the typing overlay while the textarea is focused (never competes with input)", () => {
    render(<Composer onSubmit={() => {}} placeholder="Ask Research…" />);
    const box = screen.getByLabelText(/ask or add to your brain/i);
    fireEvent.focus(box);
    expect(screen.queryByTestId("composer-typed-placeholder")).not.toBeInTheDocument();
    fireEvent.blur(box);
    expect(screen.getByTestId("composer-typed-placeholder")).toBeInTheDocument();
  });

  it("hides the overlay once the user has typed something", () => {
    render(<Composer onSubmit={() => {}} value="hello" onChange={() => {}} />);
    expect(screen.queryByTestId("composer-typed-placeholder")).not.toBeInTheDocument();
  });

  it("does not show the typing overlay for the static (unwired) shell", () => {
    render(<Composer placeholder="static" />);
    expect(screen.queryByTestId("composer-typed-placeholder")).not.toBeInTheDocument();
  });

  it("D8 — staticPlaceholder pins the plain placeholder (no animated overlay), even wired+empty+idle", () => {
    render(<Composer onSubmit={() => {}} staticPlaceholder placeholder="Ask Research…" />);
    // The animated overlay is suppressed…
    expect(screen.queryByTestId("composer-typed-placeholder")).not.toBeInTheDocument();
    // …and the plain native placeholder is shown instead.
    const box = screen.getByLabelText(/ask or add to your brain/i);
    expect(box).toHaveAttribute("placeholder", "Ask Research…");
  });
});

describe("Composer — real in-place file picker (surface 3, build-fresh)", () => {
  it("the '+' opens a real multiple file input and reports selected files WITHOUT navigating", async () => {
    const user = userEvent.setup();
    const onAddFiles = vi.fn();
    render(<Composer onSubmit={() => {}} onAddFiles={onAddFiles} placeholder="Ask…" />);

    const input = screen.getByTestId("composer-file-input") as HTMLInputElement;
    expect(input.multiple).toBe(true);
    expect(input.type).toBe("file");

    const f1 = new File(["a"], "notes.pdf", { type: "application/pdf" });
    const f2 = new File(["b"], "sync.txt", { type: "text/plain" });
    await user.upload(input, [f1, f2]);

    expect(onAddFiles).toHaveBeenCalledTimes(1);
    expect(onAddFiles.mock.calls[0][0].map((f: File) => f.name)).toEqual(["notes.pdf", "sync.txt"]);
    // Presentational shell (no router) — there is no navigation surface to trip; the contract is
    // "picking files calls onAddFiles", exercised end-to-end here.
  });

  it("the '+' button triggers the hidden file input (click delegation, no navigation)", async () => {
    const user = userEvent.setup();
    const onAddFiles = vi.fn();
    render(<Composer onSubmit={() => {}} onAddFiles={onAddFiles} />);
    const input = screen.getByTestId("composer-file-input") as HTMLInputElement;
    const clickSpy = vi.spyOn(input, "click");
    await user.click(screen.getByLabelText(/add documents/i));
    expect(clickSpy).toHaveBeenCalled();
  });

  it("falls back to onAdd (legacy/static) when no onAddFiles is given, rendering no file input", async () => {
    const user = userEvent.setup();
    const onAdd = vi.fn();
    render(<Composer onSubmit={() => {}} onAdd={onAdd} />);
    expect(screen.queryByTestId("composer-file-input")).not.toBeInTheDocument();
    await user.click(screen.getByLabelText(/add documents/i));
    expect(onAdd).toHaveBeenCalled();
  });
});
