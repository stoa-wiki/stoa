import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { SourceView } from "./SourceView";
import * as client from "../api/client";
import type { SourceContent, SourceDetail } from "../api/types";

// Mirror the router's current path+search into the DOM so a test can assert where "Back to brain"
// navigated (with `?from=` it must return to the ORIGIN conversation's `?c=`).
function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="loc">{loc.pathname + loc.search}</div>;
}

// The source reader now carries a Denoised / Raw segmented toggle. The header/metadata
// comes from getSourceDetail (title/content_type); the readable BODY of each variant comes from the
// new getSourceContent endpoint (Denoised default → cleaned text; Raw → the untouched original,
// with graceful note/is_binary/truncated states so a binary original never dumps bytes).

// Default fixture carries NO passages, so the reader falls back to the getSourceContent body — the
// existing Denoised/Raw reader behavior these tests cover. The passage-anchor deep-link behavior is
// exercised with DETAIL_PASSAGES below.
const DETAIL: SourceDetail = {
  id: "s1",
  brain_id: "b1",
  title: "Q3 launch memo",
  description: "the plan",
  content_type: "spec",
  status: "ingested",
  passages: [],
};

// A source WITH ordinal-keyed passages — the deep-link target. Each passage renders as an
// `id="passage-{ordinal}"` anchor so `#passage-{n}` lands on it (scroll + brief highlight).
const DETAIL_PASSAGES: SourceDetail = {
  ...DETAIL,
  passages: [
    { ordinal: 0, text: "First passage about pricing." },
    { ordinal: 1, text: "Second passage about the GBX integration." },
  ],
};

function mkContent(over: Partial<SourceContent> = {}): SourceContent {
  return {
    source_id: "s1", variant: "denoised", format: "markdown", text: "# Clean\ncleaned body",
    truncated: false, is_binary: false, note: null, ...over,
  };
}

function renderAt(
  path: string,
  opts: { detail?: SourceDetail | Error; denoised?: SourceContent; raw?: SourceContent } = {},
) {
  const detail = opts.detail ?? DETAIL;
  if (detail instanceof Error) {
    vi.spyOn(client, "getSourceDetail").mockRejectedValue(detail);
  } else {
    vi.spyOn(client, "getSourceDetail").mockResolvedValue(detail);
  }
  vi.spyOn(client, "getSourceContent").mockImplementation((_b, _s, variant) =>
    Promise.resolve(variant === "raw" ? (opts.raw ?? mkContent({ variant: "raw", format: "text", text: "RAW ORIGINAL" }))
                                      : (opts.denoised ?? mkContent())),
  );

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/brains/:id/sources/:sourceId" element={<SourceView />} />
          {/* Landing routes so "Back to brain" navigations resolve to something renderable. */}
          <Route path="/brains/:id" element={<div>brain workspace</div>} />
          <Route path="/" element={<div>home</div>} />
        </Routes>
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("SourceView — Denoised/Raw reader", () => {
  it("renders the source title from its metadata", async () => {
    renderAt("/brains/b1/sources/s1");
    expect(await screen.findByRole("heading", { name: /q3 launch memo/i })).toBeInTheDocument();
    expect(client.getSourceDetail).toHaveBeenCalledWith("b1", "s1");
  });

  it("defaults to Denoised and shows the cleaned text", async () => {
    renderAt("/brains/b1/sources/s1", { denoised: mkContent({ format: "markdown", text: "# Clean\ncleaned body" }) });
    expect(await screen.findByText(/cleaned body/)).toBeInTheDocument();
    expect(client.getSourceContent).toHaveBeenCalledWith("b1", "s1", "denoised");
    // The Denoised tab is selected by default.
    expect(screen.getByRole("tab", { name: /denoised/i })).toHaveAttribute("aria-selected", "true");
  });

  it("switching to Raw fetches and shows the raw original", async () => {
    renderAt("/brains/b1/sources/s1", { raw: mkContent({ variant: "raw", format: "text", text: "RAW ORIGINAL" }) });
    await screen.findByText(/cleaned body/);
    await userEvent.click(await screen.findByRole("tab", { name: /raw/i }));
    expect(await screen.findByText(/RAW ORIGINAL/)).toBeInTheDocument();
    expect(client.getSourceContent).toHaveBeenCalledWith("b1", "s1", "raw");
  });

  it("shows the honest note for a binary raw original (not bytes)", async () => {
    renderAt("/brains/b1/sources/s1", {
      raw: mkContent({ variant: "raw", format: "text", text: "", is_binary: true,
        note: "This original is a binary file (e.g. a PDF); switch to Denoised for the extracted text." }),
    });
    await screen.findByText(/cleaned body/);
    await userEvent.click(await screen.findByRole("tab", { name: /raw/i }));
    expect(await screen.findByText(/binary file|PDF/i)).toBeInTheDocument();
  });

  it("surfaces a truncation hint when the body was capped", async () => {
    renderAt("/brains/b1/sources/s1", {
      denoised: mkContent({ text: "# Big\nlots of text", truncated: true,
        note: "Truncated — this document is large." }),
    });
    expect(await screen.findByText(/truncated/i)).toBeInTheDocument();
  });

  it("renders markdown headings via the Markdown component (denoised markdown)", async () => {
    renderAt("/brains/b1/sources/s1", { denoised: mkContent({ format: "markdown", text: "# Big Heading\nbody" }) });
    expect(await screen.findByRole("heading", { name: /big heading/i })).toBeInTheDocument();
  });

  // Denoised must READ as typeset prose for a human, never raw markdown
  // source. The Markdown component (`.stoa-markdown` = the `prose` styles) turns `## Overview` into
  // a real <h2>; the literal `##` must never reach the reader.
  it("renders denoised markdown as prose, not raw source", async () => {
    renderAt("/brains/b1/sources/s1", {
      denoised: mkContent({ format: "markdown", text: "## Overview\n\nAtlas is a sync engine." }),
    });
    expect(await screen.findByRole("heading", { name: /overview/i })).toBeInTheDocument();
    expect(screen.queryByText(/## Overview/)).not.toBeInTheDocument();
  });

  // A binary original can't render inline; the honest note now carries a
  // handy "Download the original" link to the new raw byte-serving route (Content-Disposition:
  // attachment), so the reader is never a dead end.
  it("shows a Download the original link for a binary raw original", async () => {
    renderAt("/brains/b1/sources/s1", {
      raw: mkContent({ variant: "raw", format: "text", text: "", is_binary: true,
        note: "This original is a binary file (e.g. a PDF); switch to Denoised for the extracted text." }),
    });
    await screen.findByText(/cleaned body/);
    await userEvent.click(await screen.findByRole("tab", { name: /raw/i }));
    const dl = await screen.findByRole("link", { name: /download the original/i });
    expect(dl).toHaveAttribute("href", expect.stringContaining("/raw"));
  });

  // A source that was never denoised degrades gracefully: the extracted
  // passages still show as the body, WITH the honest note explaining what's shown — never an
  // empty/broken view.
  it("shows the honest note (not an empty/broken view) when there is no denoised version", async () => {
    renderAt("/brains/b1/sources/s1", {
      denoised: mkContent({ format: "text", text: "chunk one\n\nchunk two",
        note: "Showing the extracted passages — no denoised document was stored." }),
    });
    expect(await screen.findByText(/chunk one/)).toBeInTheDocument();
    expect(screen.getByText(/no denoised document was stored/i)).toBeInTheDocument();
  });

  it("shows a graceful error state when the source metadata can't be loaded", async () => {
    renderAt("/brains/b1/sources/missing", { detail: new Error("API 404: source not found") });
    expect(await screen.findByText(/couldn't open this source/i)).toBeInTheDocument();
  });

  // "Back to brain" returns to the ORIGIN conversation when the source was opened from a chat
  // (the deep-link carries `?from=<conversationId>`), else falls back to the plain brain route.
  it("'Back to brain' with `?from=<id>` returns to the conversation (`/brains/{id}?tab=interact&c=<id>`)", async () => {
    renderAt("/brains/b1/sources/s1?from=cXYZ");
    await screen.findByRole("heading", { name: /q3 launch memo/i });
    await userEvent.click(screen.getByRole("button", { name: /back to the brain/i }));
    expect(screen.getByTestId("loc").textContent).toBe("/brains/b1?tab=interact&c=cXYZ");
  });

  it("'Back to brain' WITHOUT `?from=` falls back to the plain brain route (today's behavior)", async () => {
    renderAt("/brains/b1/sources/s1");
    await screen.findByRole("heading", { name: /q3 launch memo/i });
    await userEvent.click(screen.getByRole("button", { name: /back to the brain/i }));
    expect(screen.getByTestId("loc").textContent).toBe("/brains/b1");
  });

  it("shows an actionable inline error when the content view fails to load", async () => {
    vi.spyOn(client, "getSourceDetail").mockResolvedValue(DETAIL);
    vi.spyOn(client, "getSourceContent").mockRejectedValue(new Error("API 502"));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/brains/b1/sources/s1"]}>
          <Routes>
            <Route path="/brains/:id/sources/:sourceId" element={<SourceView />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    // The header still renders (metadata loaded); only the body shows the actionable error.
    expect(await screen.findByRole("heading", { name: /q3 launch memo/i })).toBeInTheDocument();
    expect(await screen.findByText(/couldn't load this view|try again/i)).toBeInTheDocument();
  });
});

// A citation deep-links to `/brains/{id}/sources/{sid}#passage-{n}`. The reader must render
// each passage as an `id="passage-{ordinal}"` anchor and, on landing (and on later hash changes),
// scroll the targeted passage into view and briefly highlight it — the fragment format is owned by
// lib/deeplink (passageOrdinalFromHash). An absent / out-of-range hash is a graceful no-op.
describe("SourceView — passage deep-link (#passage-{n})", () => {
  it("renders each passage with an id=passage-{ordinal} anchor", async () => {
    const { container } = renderAt("/brains/b1/sources/s1", { detail: DETAIL_PASSAGES });
    expect(await screen.findByText(/First passage about pricing/)).toBeInTheDocument();
    expect(container.querySelector("#passage-0")).not.toBeNull();
    expect(container.querySelector("#passage-1")).not.toBeNull();
    expect(container.querySelector("#passage-2")).toBeNull(); // only two passages
  });

  it("with a #passage-1 hash it scrolls to AND highlights passage 1", async () => {
    let scrolledEl: Element | null = null;
    vi.spyOn(HTMLElement.prototype, "scrollIntoView").mockImplementation(function (this: Element) {
      scrolledEl = this;
    });

    const { container } = renderAt("/brains/b1/sources/s1#passage-1", { detail: DETAIL_PASSAGES });
    await screen.findByText(/Second passage about the GBX integration/);

    // It scrolled the correct anchor (passage 1, NOT passage 0) into view…
    await waitFor(() => expect(scrolledEl).not.toBeNull());
    expect((scrolledEl as unknown as HTMLElement).id).toBe("passage-1");
    // …and marked it as the highlighted target.
    await waitFor(() =>
      expect(container.querySelector("#passage-1")).toHaveAttribute("data-highlighted", "true"),
    );
    // The non-targeted passage is not highlighted.
    expect(container.querySelector("#passage-0")).not.toHaveAttribute("data-highlighted", "true");
  });

  it("an out-of-range #passage-{n} hash is a graceful no-op (no scroll, no highlight)", async () => {
    const scrollSpy = vi
      .spyOn(HTMLElement.prototype, "scrollIntoView")
      .mockImplementation(() => {});

    const { container } = renderAt("/brains/b1/sources/s1#passage-99", { detail: DETAIL_PASSAGES });
    await screen.findByText(/First passage about pricing/);

    // Anchors still rendered, but nothing was scrolled to or highlighted (99 doesn't exist).
    expect(container.querySelector("#passage-0")).not.toBeNull();
    await waitFor(() =>
      expect(container.querySelector("[data-highlighted='true']")).toBeNull(),
    );
    expect(scrollSpy).not.toHaveBeenCalled();
  });

  it("no hash → anchors render but nothing scrolls (no-op)", async () => {
    const scrollSpy = vi
      .spyOn(HTMLElement.prototype, "scrollIntoView")
      .mockImplementation(() => {});
    const { container } = renderAt("/brains/b1/sources/s1", { detail: DETAIL_PASSAGES });
    await screen.findByText(/First passage about pricing/);
    expect(container.querySelector("#passage-0")).not.toBeNull();
    expect(scrollSpy).not.toHaveBeenCalled();
  });
});
