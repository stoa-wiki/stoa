import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SkillCallout } from "./SkillCallout";
import { STOA_SKILL, IMPORT_GESTURES } from "./skill";

// jsdom exposes navigator.clipboard as a getter-only accessor, so Object.assign can't replace it —
// defineProperty (configurable) installs a spy-able writeText we can re-stub per test.
function stubClipboard() {
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
    configurable: true,
  });
}

beforeEach(stubClipboard);

describe.each(["banner", "footer"] as const)("SkillCallout variant=%s", (variant) => {
  it("renders the standard-format framing line so the user knows it's an open standard", () => {
    render(<SkillCallout variant={variant} />);
    expect(screen.getByText(/import it into any skills-capable client/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /agentskills\.io/i })).toBeInTheDocument();
  });

  it("Copy copies the REAL committed SKILL.md body (no forked text)", async () => {
    // Use the direct userEvent API (not .setup()) — .setup() installs its OWN clipboard stub that
    // shadows our spy; the direct API leaves navigator.clipboard as our defineProperty stub.
    render(<SkillCallout variant={variant} />);
    await userEvent.click(screen.getByRole("button", { name: /copy/i }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(STOA_SKILL.body);
  });

  it("View toggles the raw SKILL.md body into view (and hides it again)", async () => {
    const user = userEvent.setup();
    render(<SkillCallout variant={variant} />);
    // Hidden until View is clicked. Assert on a distinctive line from the real artifact.
    expect(screen.queryByText(/What stoa is/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^view$/i }));
    expect(screen.getByText(/What stoa is/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^hide$/i }));
    expect(screen.queryByText(/What stoa is/i)).not.toBeInTheDocument();
  });

  it("offers a Download SKILL.md action pointing at the real body via a data URL", () => {
    render(<SkillCallout variant={variant} />);
    const dl = screen.getByRole("link", { name: /download skill\.md/i });
    expect(dl).toHaveAttribute("download", "SKILL.md");
    const href = dl.getAttribute("href")!;
    expect(href.startsWith("data:text/markdown")).toBe(true);
    expect(decodeURIComponent(href.split(",")[1])).toBe(STOA_SKILL.body);
  });

  it("shows the 3 grouped-gesture import blurbs behind the 'How to import' expander", async () => {
    const user = userEvent.setup();
    render(<SkillCallout variant={variant} />);
    // Behind an expander to stay slim — blurbs aren't visible until opened.
    expect(screen.queryByText(IMPORT_GESTURES[0].detail)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /how to import/i }));
    for (const g of IMPORT_GESTURES) {
      expect(screen.getByText(g.title)).toBeInTheDocument();
      expect(screen.getByText(g.detail)).toBeInTheDocument();
    }
  });
});

describe("SkillCallout variant framing", () => {
  it("banner surfaces the skill name + summary; footer leads with the 'pairs with the connector' reminder", () => {
    const { unmount } = render(<SkillCallout variant="banner" />);
    expect(screen.getByText(STOA_SKILL.name)).toBeInTheDocument();
    expect(screen.getByText(STOA_SKILL.summary)).toBeInTheDocument();
    unmount();

    render(<SkillCallout variant="footer" />);
    expect(screen.getByText(/pairs with the connector/i)).toBeInTheDocument();
  });

  it("both variants render the SAME shared controls (Copy value is identical — one artifact)", async () => {
    // Direct userEvent API so our navigator.clipboard spy survives (see the Copy test above).
    const { unmount } = render(<SkillCallout variant="banner" />);
    await userEvent.click(screen.getByRole("button", { name: /copy/i }));
    const bannerCopy = (navigator.clipboard.writeText as ReturnType<typeof vi.fn>).mock.calls[0][0];
    unmount();

    stubClipboard();
    render(<SkillCallout variant="footer" />);
    await userEvent.click(screen.getByRole("button", { name: /copy/i }));
    const footerCopy = (navigator.clipboard.writeText as ReturnType<typeof vi.fn>).mock.calls[0][0];

    expect(bannerCopy).toBe(footerCopy);
    expect(bannerCopy).toBe(STOA_SKILL.body);
  });
});
