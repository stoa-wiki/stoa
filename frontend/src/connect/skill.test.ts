import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { STOA_SKILL, IMPORT_GESTURES } from "./skill";

// The committed canonical artifact, read independently off disk (NOT via the same `?raw` import the
// module uses) so this genuinely proves the UI shows the SAME file — no second copy, no drift.
const here = dirname(fileURLToPath(import.meta.url));
const committed = readFileSync(
  join(here, "..", "..", "..", "docs", "connect", "stoa.skill.md"),
  "utf8",
);

describe("STOA_SKILL", () => {
  it("its body equals the committed docs/connect/stoa.skill.md (one source, no drift)", () => {
    expect(STOA_SKILL.body).toBe(committed);
  });

  it("points at the ONE canonical artifact with the SKILL.md name as its id", () => {
    expect(STOA_SKILL.artifactPath).toBe("docs/connect/stoa.skill.md");
    // id == the SKILL.md `name` frontmatter (the standard's slug).
    expect(STOA_SKILL.id).toBe("stoa-knowledge-base");
    expect(committed).toContain(`name: ${STOA_SKILL.id}`);
    expect(STOA_SKILL.name).toBeTruthy();
    expect(STOA_SKILL.summary).toBeTruthy();
  });
});

describe("IMPORT_GESTURES", () => {
  it("has the 3 grouped-gesture blurbs (upload / drop-in / cli), not a per-client map", () => {
    expect(IMPORT_GESTURES).toHaveLength(3);
    for (const g of IMPORT_GESTURES) {
      expect(g.title).toBeTruthy();
      expect(g.detail).toBeTruthy();
      expect(g.clients).toBeTruthy();
    }
  });

  it("names the expected clients across the gestures", () => {
    const all = IMPORT_GESTURES.map((g) => `${g.title} ${g.clients}`).join(" ");
    for (const client of ["Claude.ai", "ChatGPT", "Claude Code", "Cursor", "Gemini CLI", "openclaw", "hermes"]) {
      expect(all, `missing ${client}`).toContain(client);
    }
  });
});
