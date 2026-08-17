import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { BrainProvider } from "@/state/BrainContext";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ConceptView } from "@/views/wiki/ConceptView";
import * as client from "@/api/client";
import type { ConceptDetail, KeyClaim, PageDetail, FavoriteItem } from "@/api/types";

// The ConceptView reading pane: the trust core of stoa's auto-generated cited wiki.
// Type + alias chips, title, provenance line, a structured-facts card with claim-level citations
// (hover/click → evidence peek showing source_title + passage), related-concept chips that WRAP,
// the synthesized wiki prose, a "built from" list, and a quiet metadata footer. We drive real
// behavior against mocked endpoints (getConceptDetail + getPage).

function mkClaim(over: Partial<KeyClaim> = {}): KeyClaim {
  return {
    id: "c1", text: "Ships in Q3", source_id: "s1", source_title: "Spec.pdf",
    passage: "…the launch is targeted for Q3…",
    source_quote: null, source_verified: true, passage_ordinal: null,
    valid_from: null, valid_to: null, valid_precision: null, ...over,
  };
}

function mkConcept(over: Partial<ConceptDetail> = {}): ConceptDetail {
  return {
    id: "n1",
    name: "Atlas",
    type: "Project",
    aliases: ["the engine"],
    summary: "Atlas is the core engine.",
    key_claims: [mkClaim()],
    related: [{ id: "n2", name: "CRDT", type: "Concept", relation: "merges edits with" }],
    backlinks: [{ id: "n3", name: "Roadmap", type: "Project", relation: "planned in" }],
    built_from: [{ source_id: "s1", title: "Spec.pdf", content_type: "spec" }],
    page_path: "entities/atlas.md",
    ...over,
  };
}

function mkPage(over: Partial<PageDetail> = {}): PageDetail {
  return {
    path: "entities/atlas.md",
    kind: "entity",
    title: "Atlas",
    body: "## Overview\nAtlas is the synthesized prose article.",
    updated_at: "2026-07-14T10:00:00Z",
    links: [],
    backlinks: [],
    ...over,
  };
}

function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location">{loc.pathname + loc.search + loc.hash}</div>;
}

function renderConcept(opts: {
  concept?: ConceptDetail | (() => Promise<ConceptDetail>);
  page?: PageDetail;
  conceptReject?: boolean;
  pageReject?: boolean;
  favorites?: FavoriteItem[];
} = {}) {
  const concept = opts.concept ?? mkConcept();
  const page = opts.page ?? mkPage();

  if (opts.conceptReject) {
    vi.spyOn(client, "getConceptDetail").mockRejectedValue(new Error("API 404: not found"));
  } else {
    vi.spyOn(client, "getConceptDetail").mockResolvedValue(
      concept as ConceptDetail,
    );
  }
  if (opts.pageReject) {
    vi.spyOn(client, "getPage").mockRejectedValue(new Error("API 404: no page"));
  } else {
    vi.spyOn(client, "getPage").mockResolvedValue(page);
  }
  vi.spyOn(client, "listFavorites").mockResolvedValue(opts.favorites ?? []);
  vi.spyOn(client, "toggleFavorite").mockResolvedValue({
    item_type: "concept", item_ref: "n1", brain_id: "b1", favorite: true,
  });

  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/brains/b1/wiki/concepts/n1"]}>
        <BrainProvider>
          <TooltipProvider delayDuration={0}>
            <Routes>
              <Route
                path="/brains/:id/wiki/concepts/:conceptId"
                element={<ConceptView brainId="b1" nodeId="n1" />}
              />
              {/* The source deep-link target — a marker so navigation resolves to a real route. */}
              <Route path="/brains/:id/sources/:sourceId" element={<div>source page</div>} />
            </Routes>
            <LocationDisplay />
          </TooltipProvider>
        </BrainProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("ConceptView", () => {
  it("renders the facts card: type, aliases, and key claims", async () => {
    renderConcept();
    expect(await screen.findByText("Atlas")).toBeInTheDocument();
    // "the engine" alias renders as a chip (both in the topline + the facts "Also known as" block).
    expect(screen.getAllByText(/the engine/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Ships in Q3/)).toBeInTheDocument(); // key claim
  });

  it("shows a provenance line with source + claim counts", async () => {
    renderConcept();
    const prov = await screen.findByTestId("provenance-line");
    expect(prov).toHaveTextContent(/built by stoa from/i);
    expect(prov).toHaveTextContent(/1 source/i);
    expect(prov).toHaveTextContent(/1 claim/i);
  });

  it("renders a citation marker per key claim; the peek shows the source passage", async () => {
    renderConcept();
    const marker = await screen.findByRole("button", { name: /citation/i });
    await userEvent.hover(marker);
    // the evidence peek shows the source title + the exact passage. (Radix Tooltip renders the
    // content twice — a visible copy + a visually-hidden a11y copy — so we assert "at least one".)
    expect(await screen.findAllByText(/Spec/)).not.toHaveLength(0);
    expect(await screen.findAllByText(/the launch is targeted for Q3/)).not.toHaveLength(0);
  });

  it("renders related-concept chips inline and they wrap (flex-wrap, not overflow-x)", async () => {
    renderConcept();
    const chip = await screen.findByText(/CRDT/);
    const container = chip.closest("[data-testid='related-chips']");
    expect(container).not.toBeNull();
    expect(container?.className).toMatch(/flex-wrap/);
  });

  it("renders the wiki prose from the page body", async () => {
    renderConcept();
    expect(await screen.findByText(/Atlas is the synthesized prose article/)).toBeInTheDocument();
  });

  it("lists the built-from sources", async () => {
    renderConcept();
    const builtFrom = await screen.findByTestId("built-from");
    expect(builtFrom).toHaveTextContent(/Spec\.pdf/);
  });

  it("shows a quiet metadata footer with linked-from / sources / related counts", async () => {
    renderConcept();
    const footer = await screen.findByTestId("meta-footer");
    expect(footer).toHaveTextContent(/1 linked from/i);
    expect(footer).toHaveTextContent(/1 source/i);
    expect(footer).toHaveTextContent(/1 related/i);
  });

  it("does not break when a claim's passage is null (shows the source title only)", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [mkClaim({ passage: null, source_title: "Memo.txt", source_id: "s2" })],
      }),
    });
    const marker = await screen.findByRole("button", { name: /citation/i });
    await userEvent.hover(marker);
    expect(await screen.findAllByText(/Memo/)).not.toHaveLength(0);
  });

  it("still renders the facts card when the prose page fails to load", async () => {
    renderConcept({ pageReject: true });
    expect(await screen.findByText("Atlas")).toBeInTheDocument();
    // a soft note that the article couldn't be loaded, but the concept itself is intact
    expect(await screen.findByText(/Ships in Q3/)).toBeInTheDocument();
  });

  it("shows a graceful error when the concept fails to load", async () => {
    renderConcept({ conceptReject: true });
    expect(await screen.findByText(/couldn't load this concept/i)).toBeInTheDocument();
    // and never throws / leaves a bare stack trace
    expect(screen.queryByText("Atlas")).not.toBeInTheDocument();
  });

  // The citation marker must READ clearly as a citation, not a tiny generic
  // "cite" pill. It now labels the source (a doc-icon + the short source name), so the marker is
  // self-describing at a glance. It stays a real button that opens the source + peeks the passage.
  it("labels the citation marker with the source (not the generic word 'cite')", async () => {
    renderConcept();
    const marker = await screen.findByRole("button", { name: /citation/i });
    // the marker's visible text names the source ("Spec"), not the opaque word "cite"
    expect(marker).toHaveTextContent(/Spec/);
    expect(marker).not.toHaveTextContent(/cite/i);
    // still a real navigable button — clicking opens the source deep-link
    await userEvent.click(marker);
    await waitFor(() =>
      expect(screen.getByTestId("location").textContent).toContain("/brains/b1/sources/s1"),
    );
  });

  // Related-concept chips must READ as clickable, and the relation label
  // ("merges edits with") must be LEGIBLE — no longer the near-invisible `text-ink-faint`, but a
  // readable muted tone, consistent with the drawer's linked-from relations.
  it("renders related chips as clickable links with a legible (non-faint) relation label", async () => {
    renderConcept();
    // the chip is an interactive button that navigates to the related concept
    const chip = await screen.findByRole("button", { name: /CRDT/ });
    expect(chip.tagName).toBe("BUTTON");
    // the relation reads legibly — a readable muted tone, NOT the faint token
    const rel = screen.getByText("merges edits with");
    expect(rel.className).toMatch(/text-muted-foreground/);
    expect(rel.className).not.toMatch(/ink-faint/);
    // and clicking the chip navigates to that concept
    await userEvent.click(chip);
    await waitFor(() =>
      expect(screen.getByTestId("location").textContent).toContain("/brains/b1/wiki/concepts/n2"),
    );
  });

  // A related chip must READ naturally from the viewed concept's perspective: the
  // relation VERB comes BEFORE the related name, so it reads "uses AWS Bedrock" (not the awkward
  // "AWS Bedrock uses"). We assert DOM order: the relation text precedes the name text in the chip.
  it("reads the relation verb before the name in a related chip ('uses AWS Bedrock')", async () => {
    renderConcept({
      concept: mkConcept({
        related: [{ id: "n1", name: "AWS Bedrock", type: "Organization", relation: "uses" }],
      }),
    });
    const chip = await screen.findByRole("button", { name: /AWS Bedrock/ });
    const text = chip.textContent ?? "";
    // both are present, and the relation verb comes FIRST — so it reads "uses AWS Bedrock"
    expect(text.indexOf("uses")).toBeGreaterThanOrEqual(0);
    expect(text.indexOf("AWS Bedrock")).toBeGreaterThanOrEqual(0);
    expect(text.indexOf("uses")).toBeLessThan(text.indexOf("AWS Bedrock"));
  });

  // The synthesized prose has a `## Relationships` section with `[[wikilinks]]` the
  // backend emits (already slugified, e.g. `[[crdt]]`). They must render as CLICKABLE links that
  // navigate to the neighbor's concept page — resolved by slug against the concept's OWN loaded
  // related/backlink neighbors — never as literal `[[ ]]` text. A slug we can't resolve stays
  // plain text (never a dead link).
  function renderProse() {
    return renderConcept({
      concept: mkConcept({
        related: [{ id: "n-crdt", name: "CRDT", type: "Concept", relation: "uses" }],
      }),
      page: mkPage({
        body: "## Relationships\n\n- uses [[crdt]]\n\nAtlas relates to [[unknown-thing]] too.",
      }),
    });
  }

  it("renders a [[wikilink]] whose slug matches a related concept as a clickable link", async () => {
    renderProse();
    const link = await screen.findByRole("link", { name: /crdt/i }); // the [[crdt]] became a link
    expect(link).toBeInTheDocument();
    // on-brand terracotta link treatment (text-primary), not the near-invisible --accent
    expect(link.className).toMatch(/text-primary/);
  });

  it("navigates to the concept route when a wikilink is clicked", async () => {
    renderProse();
    await userEvent.click(await screen.findByRole("link", { name: /^crdt$/i }));
    await waitFor(() =>
      expect(screen.getByTestId("location").textContent).toContain(
        "/brains/b1/wiki/concepts/n-crdt",
      ),
    );
  });

  it("renders an unresolved [[wikilink]] as plain text, not a broken link", async () => {
    renderProse();
    expect(await screen.findByText(/unknown-thing/i)).toBeInTheDocument(); // shown…
    expect(
      screen.queryByRole("link", { name: /unknown-thing/i }),
    ).not.toBeInTheDocument(); // …but NOT a link
  });

  it("still renders the prose markdown (headings/prose), not literal [[ ]]", async () => {
    renderProse();
    await screen.findByRole("link", { name: /^crdt$/i });
    expect(screen.queryByText(/\[\[crdt\]\]/)).not.toBeInTheDocument(); // no literal double-brackets
    expect(screen.getByRole("heading", { name: /relationships/i })).toBeInTheDocument();
  });

  // --- Verbatim source_quote + the passage deep-link + a calm
  // "source not verified" affordance for a flagged claim. The trust surface: every claim shows the
  // EXACT quote it was drawn from, links to that exact passage, and — only when stoa couldn't locate
  // the quote — carries a quiet, non-alarming note. Verified claims carry no such note.
  it("renders a claim's verbatim source_quote in the evidence peek", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [mkClaim({ source_quote: "revenue grew 40% year over year", passage: null })],
      }),
    });
    const marker = await screen.findByRole("button", { name: /citation/i });
    await userEvent.hover(marker);
    expect(await screen.findAllByText(/revenue grew 40% year over year/)).not.toHaveLength(0);
  });

  it("deep-links the citation to the exact passage (#passage-{ordinal})", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [mkClaim({ source_id: "s1", passage_ordinal: 4 })],
      }),
    });
    const marker = await screen.findByRole("button", { name: /citation/i });
    await userEvent.click(marker);
    await waitFor(() =>
      expect(screen.getByTestId("location").textContent).toContain(
        "/brains/b1/sources/s1#passage-4",
      ),
    );
  });

  it("shows a calm, muted 'source not verified' affordance for a flagged claim", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [mkClaim({ source_verified: false, source_quote: null })],
      }),
    });
    await screen.findByText("Atlas");
    const flag = await screen.findByTestId("unverified-flag");
    expect(flag).toHaveTextContent(/not verified/i);
    // calm, NOT a red error: the applied Badge variant is a soft caution, never `destructive`.
    expect(flag.getAttribute("data-variant")).not.toBe("destructive");
    expect(flag.className).not.toMatch(/\btext-red|\bbg-red|text-destructive|bg-destructive/);
    // no alarming words leak through to the reader
    expect(flag.textContent ?? "").not.toMatch(/error|fabricat|danger|warning|failed/i);
  });

  it("shows NO verification flag for a verified claim", async () => {
    renderConcept({
      concept: mkConcept({ key_claims: [mkClaim({ source_verified: true })] }),
    });
    await screen.findByText(/Ships in Q3/);
    expect(screen.queryByTestId("unverified-flag")).not.toBeInTheDocument();
  });

  it("does not leak backend jargon into the facts card", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [mkClaim({ source_verified: false, source_quote: null })],
      }),
    });
    const pane = await screen.findByTestId("wiki-reading-pane");
    const txt = pane.textContent ?? "";
    // none of the raw field names / internal terms reach the reader
    for (const jargon of ["source_verified", "source_quote", "passage_ordinal", "chunk_id", "chunk"]) {
      expect(txt).not.toContain(jargon);
    }
  });

  // --- Bitemporal-lite valid-time. A claim's real-world validity interval reads
  // as a small muted chip next to the claim ("2018–2022" / "since 2019"), formatted per the stated
  // precision. Coexisting time-scoped claims read as a clean history, not clutter. A claim with no
  // real-world date shows nothing; no backend jargon (valid_precision / "bitemporal") reaches the reader.
  it("renders a claim's real-world validity interval as a muted chip (year range)", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [
          mkClaim({
            text: "Jane Doe is CEO",
            valid_from: "2018-01-01T00:00:00Z",
            valid_to: "2022-01-01T00:00:00Z",
            valid_precision: "year",
          }),
        ],
      }),
    });
    await screen.findByText(/Jane Doe is CEO/);
    const chip = await screen.findByTestId("valid-interval");
    expect(chip).toHaveTextContent("2018–2022");
    // calm/muted, never a red destructive status
    expect(chip.getAttribute("data-variant")).not.toBe("destructive");
    expect(chip.className).not.toMatch(/\btext-red|\bbg-red|text-destructive|bg-destructive/);
  });

  it("formats an open-ended interval as 'since <year>'", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [mkClaim({ valid_from: "2019-01-01T00:00:00Z", valid_to: null, valid_precision: "year" })],
      }),
    });
    const chip = await screen.findByTestId("valid-interval");
    expect(chip).toHaveTextContent(/since 2019/);
  });

  it("formats a month-precision endpoint as 'Mon YYYY'", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [mkClaim({ valid_from: "2020-06-01T00:00:00Z", valid_to: null, valid_precision: "month" })],
      }),
    });
    const chip = await screen.findByTestId("valid-interval");
    expect(chip).toHaveTextContent(/since Jun 2020/);
  });

  it("renders NO interval chip for a claim without valid-time", async () => {
    renderConcept({ concept: mkConcept({ key_claims: [mkClaim()] }) }); // valid_* all null by default
    await screen.findByText(/Ships in Q3/);
    expect(screen.queryByTestId("valid-interval")).not.toBeInTheDocument();
  });

  it("does not leak Feature C jargon (valid_precision / 'bitemporal') into the facts card", async () => {
    renderConcept({
      concept: mkConcept({
        key_claims: [
          mkClaim({
            valid_from: "2018-01-01T00:00:00Z",
            valid_to: "2022-01-01T00:00:00Z",
            valid_precision: "year",
          }),
        ],
      }),
    });
    const pane = await screen.findByTestId("wiki-reading-pane");
    const txt = pane.textContent ?? "";
    for (const jargon of ["valid_from", "valid_to", "valid_precision", "bitemporal"]) {
      expect(txt).not.toContain(jargon);
    }
  });
});
