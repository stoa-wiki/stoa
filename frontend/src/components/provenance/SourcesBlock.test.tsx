import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { SourcesBlock } from "./SourcesBlock";
import type { SourceProvenance } from "@/api/types";

// react-router's useNavigate needs a router; wrap in one.
function renderBlock(sources: SourceProvenance[]) {
  return render(
    <MemoryRouter>
      <SourcesBlock sources={sources} />
    </MemoryRouter>,
  );
}

// Mirror the router's current path+search so a click-through can be asserted (the source
// deep-link carries `?from=<originConversationId>` for "Back to brain").
function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="loc">{loc.pathname + loc.search + loc.hash}</div>;
}

describe("SourcesBlock — D10 clean presentation (count + per-source citation pill)", () => {
  it("the header count is the number of DOCUMENTS (2 sources = 2 docs), not citation markers", () => {
    // 2 source docs; one backs 4 passages (n=[2,3,4,5]), one backs 2 (n=[6,8]) — 6 citations total.
    const sources: SourceProvenance[] = [
      { n: [2, 3, 4, 5], source_id: "s1", source_title: "pricing.pdf", stoa_url: "" },
      { n: [6, 8], source_id: "s2", source_title: "sync.txt", stoa_url: "" },
    ];
    renderBlock(sources);
    // "Sources (2)" — 2 documents.
    expect(screen.getByText(/sources \(2\)/i)).toBeInTheDocument();
  });

  it("does NOT stack the raw citation indices ('2, 3, 4, 5') anywhere — shows a tidy 'cited N×' pill", () => {
    const sources: SourceProvenance[] = [
      { n: [2, 3, 4, 5], source_id: "s1", source_title: "pricing.pdf", stoa_url: "" },
      { n: [6, 8], source_id: "s2", source_title: "sync.txt", stoa_url: "" },
    ];
    const { container } = renderBlock(sources);
    // The ugly stacked index list is gone.
    expect(container.textContent).not.toContain("2, 3, 4, 5");
    expect(container.textContent).not.toContain("6, 8");
    // Instead: a clean per-source citation count pill.
    expect(screen.getByText(/cited 4×/i)).toBeInTheDocument();
    expect(screen.getByText(/cited 2×/i)).toBeInTheDocument();
    // The leading ordinal is the source's list position (a single clean number), not the indices.
    expect(screen.getByText("1")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
  });

  it("a single-citation source shows NO count pill (nothing to count)", () => {
    const sources: SourceProvenance[] = [
      { n: [1], source_id: "s1", source_title: "solo.pdf", stoa_url: "" },
    ];
    renderBlock(sources);
    expect(screen.queryByText(/cited/i)).not.toBeInTheDocument();
    expect(screen.getByText(/sources \(1\)/i)).toBeInTheDocument();
  });

  it("source row exposes all citation numbers it backs via data-cite-n", () => {
    // One doc backs citation markers [2] and [4]; the row should expose both so a later task
    // can scroll to this source when an inline [n] marker is clicked.
    const sources: SourceProvenance[] = [
      { n: [2, 4], source_id: "s1", source_title: "Doc A", stoa_url: "" },
    ];
    const { container } = renderBlock(sources);
    const row = container.querySelector("[data-cite-n]");
    expect(row?.getAttribute("data-cite-n")).toBe("2 4");
  });

  // A source opened from a chat carries `?from=<originConversationId>` (BEFORE the
  // `#passage-n` hash) so SourceView's "Back to brain" can return to that conversation.
  it("appends `?from=<originConversationId>` (before the #passage hash) when opening a source", async () => {
    const sources: SourceProvenance[] = [
      { n: [1], source_id: "s1", source_title: "memo.txt", brain_id: "b1",
        stoa_url: "http://localhost:3000/brains/b1/sources/s1#passage-3" },
    ];
    render(
      <MemoryRouter>
        <Routes>
          <Route path="*" element={<SourcesBlock sources={sources} originConversationId="cABC" />} />
        </Routes>
        <LocationProbe />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole("button", { name: /open memo\.txt in stoa/i }));
    // `?from=` inserted before the hash → the passage anchor is preserved.
    expect(screen.getByTestId("loc").textContent).toBe("/brains/b1/sources/s1?from=cABC#passage-3");
  });

  it("omits `?from=` when no originConversationId is given (link unchanged)", async () => {
    const sources: SourceProvenance[] = [
      { n: [1], source_id: "s1", source_title: "memo.txt", brain_id: "b1",
        stoa_url: "http://localhost:3000/brains/b1/sources/s1#passage-0" },
    ];
    render(
      <MemoryRouter>
        <Routes>
          <Route path="*" element={<SourcesBlock sources={sources} />} />
        </Routes>
        <LocationProbe />
      </MemoryRouter>,
    );
    await userEvent.click(screen.getByRole("button", { name: /open memo\.txt in stoa/i }));
    expect(screen.getByTestId("loc").textContent).toBe("/brains/b1/sources/s1#passage-0");
  });
});
