import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Wand2 } from "lucide-react";
import { ViewSwitcher } from "./ViewSwitcher";

// The segmented control the Connect page uses for Guided / All clients. Fixed the
// "icons not centered" bug: an icon inside a label must sit vertically centered with its text.

describe("ViewSwitcher", () => {
  const OPTIONS = [
    { value: "guided", label: <><Wand2 className="size-3.5" aria-hidden /> Guided</> },
    { value: "all", label: "All clients" },
  ];

  it("renders each option as a tab and reports the active one", () => {
    render(<ViewSwitcher options={OPTIONS} value="guided" onChange={() => {}} />);
    const guided = screen.getByRole("tab", { name: /guided/i });
    expect(guided).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tab", { name: /all clients/i })).toHaveAttribute("aria-selected", "false");
  });

  it("calls onChange with the option value when a tab is clicked", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<ViewSwitcher options={OPTIONS} value="guided" onChange={onChange} />);
    await user.click(screen.getByRole("tab", { name: /all clients/i }));
    expect(onChange).toHaveBeenCalledWith("all");
  });

  it("centers an icon with its label — the label wrapper is a flex row with items-center (the layout fix)", () => {
    render(<ViewSwitcher options={OPTIONS} value="guided" onChange={() => {}} />);
    const guided = screen.getByRole("tab", { name: /guided/i });
    // The wrapper span around the label content must be inline-flex + items-center so the SVG
    // vertically centers with the text (a plain inline span dropped the icon to the baseline).
    const wrapper = guided.querySelector("span.relative")!;
    expect(wrapper).toBeTruthy();
    expect(wrapper.className).toContain("inline-flex");
    expect(wrapper.className).toContain("items-center");
    // …and the icon actually lives inside that centered wrapper.
    expect(wrapper.querySelector("svg")).toBeTruthy();
  });
});
