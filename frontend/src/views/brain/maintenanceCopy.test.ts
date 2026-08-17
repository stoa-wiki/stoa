import { describe, expect, it } from "vitest";
import {
  KIND_META, KIND_ORDER, TIER_ORDER, compositionLine, metaFor, statLabel, tierOf,
} from "./maintenanceCopy";
import type { BrainHealthStats } from "../../api/types";

// The Health tab's copy is the whole UX contract: OWA framing (missing/sparse is NORMAL, never a
// defect), a calm feeling-based tier per kind, and a caveman one-liner for every kind. These tests
// pin that contract so a future copy edit can't quietly reintroduce alarm/jargon.

describe("maintenanceCopy — tier model", () => {
  it("assigns the locked tier per kind", () => {
    // ④ worth deciding — the ONE genuinely-important thing (conflicting facts), surfaced with humility.
    expect(metaFor("contradiction").tier).toBe("worth_deciding");
    // ③ worth a look — possible duplicates (the thing that actually causes wrong answers if merged wrong).
    expect(metaFor("duplicate_node").tier).toBe("worth_a_look");
    expect(metaFor("duplicate_type").tier).toBe("worth_a_look");
    // ② worth knowing — calm stats/opportunities, never a to-do wall.
    expect(metaFor("empty_entity").tier).toBe("worth_knowing");
    expect(metaFor("orphan_page").tier).toBe("worth_knowing");
    expect(metaFor("stale_claim").tier).toBe("worth_knowing");
    expect(metaFor("dangling_link").tier).toBe("worth_knowing");
    expect(metaFor("duplicate_relation").tier).toBe("worth_knowing");
  });

  it("TIER_ORDER is worth_deciding → worth_a_look → worth_knowing", () => {
    expect(TIER_ORDER).toEqual(["worth_deciding", "worth_a_look", "worth_knowing"]);
  });

  it("tierOf(kind) mirrors the meta tier and falls back safely", () => {
    expect(tierOf("contradiction")).toBe("worth_deciding");
    expect(tierOf("empty_entity")).toBe("worth_knowing");
    // An unknown kind never throws — it degrades to the calmest tier.
    expect(tierOf("some_future_kind")).toBe("worth_knowing");
  });

  it("KIND_ORDER lists every known kind exactly once, tier-ordered", () => {
    const keys = Object.keys(KIND_META).sort();
    expect([...KIND_ORDER].sort()).toEqual(keys);
    // Within KIND_ORDER, tiers never interleave (deciding before a-look before knowing).
    const ranks = KIND_ORDER.map((k) => TIER_ORDER.indexOf(tierOf(k)));
    expect(ranks).toEqual([...ranks].sort((a, b) => a - b));
  });
});

describe("maintenanceCopy — empty_entity (report-only, worth knowing)", () => {
  it("is report-only with a calm heading + a jargon-free explain", () => {
    const m = metaFor("empty_entity");
    expect(m.actionable).toBe(false);
    expect(m.heading).toMatch(/no facts yet/i);
    expect(m.explain.length).toBeGreaterThan(10);
    expect(m.explain).toMatch(/normal/i);       // OWA: framed as the normal, expected state.
    expect(m.explain).not.toMatch(/vector|embedding|node|edge|claim\b/i);   // no engine jargon.
  });
});

describe("maintenanceCopy — orphan_page reframed as 'Unlinked pages'", () => {
  it("is worth_knowing, calm heading, still-searchable framing (delete never pushed in copy)", () => {
    const m = metaFor("orphan_page");
    expect(m.tier).toBe("worth_knowing");
    expect(m.heading).toMatch(/unlinked pages/i);
    expect(m.explain).toMatch(/searchable/i);   // reassures: they're fine, just not linked.
  });
});

describe("maintenanceCopy — every kind has a caveman explain, no defect language", () => {
  const DEFECT = /\b(error|problem|bad|broken|wrong|junk|fail)\b/i;

  it("every kind carries a non-empty explain", () => {
    for (const kind of KIND_ORDER) {
      expect(metaFor(kind).explain, kind).toBeTruthy();
      expect(metaFor(kind).explain.length, kind).toBeGreaterThan(10);
    }
  });

  it("no explain or heading uses defect words (OWA: opportunity, not error)", () => {
    for (const kind of KIND_ORDER) {
      const m = metaFor(kind);
      expect(m.explain, `${kind} explain`).not.toMatch(DEFECT);
      expect(m.heading, `${kind} heading`).not.toMatch(DEFECT);
      expect(m.what, `${kind} what`).not.toMatch(DEFECT);
    }
  });
});

describe("maintenanceCopy — stat copy helpers", () => {
  const STATS: BrainHealthStats = { entities: 117, facts: 200, pages: 43, sources: 12 };

  it("compositionLine reads as a calm glanceable line", () => {
    expect(compositionLine(STATS)).toBe("117 entities · 200 facts · 43 pages");
  });

  it("compositionLine pluralizes singular counts", () => {
    expect(compositionLine({ entities: 1, facts: 1, pages: 1, sources: 0 }))
      .toBe("1 entity · 1 fact · 1 page");
  });

  it("statLabel frames empty entities against the entity denominator", () => {
    // "35 of 117 entities are still just names" — the positive-denominator reframe.
    expect(statLabel("empty_entity", 35, STATS)).toBe("35 of 117 entities are still just names");
    expect(statLabel("empty_entity", 1, STATS)).toBe("1 of 117 entities is still just a name");
  });

  it("statLabel frames unlinked pages + stale facts calmly", () => {
    expect(statLabel("orphan_page", 12, STATS)).toMatch(/12 pages.*aren.?t linked/i);
    expect(statLabel("orphan_page", 1, STATS)).toMatch(/1 page.*isn.?t linked/i);
    expect(statLabel("stale_claim", 3, STATS)).toMatch(/3 facts/i);
  });
});
