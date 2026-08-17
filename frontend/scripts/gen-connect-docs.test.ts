import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { buildArtifacts, renderFrontmatter } from "./gen-connect-docs";
import manifest from "../../docs/connect/mcp-surface.json";

const M = manifest as { tools: any[]; errors: any[] };

// Count markdown COLUMN SEPARATORS in a table row = a '|' NOT preceded by a backslash.
// An un-escaped pipe inside a cell adds a phantom column; an escaped one (\|) does not.
function columnSeparators(row: string): number {
  return (row.match(/(?<!\\)\|/g) ?? []).length;
}

describe("buildArtifacts", () => {
  const arts = buildArtifacts(M);

  it("emits one doc per client + the index + the skill + server.json", () => {
    expect(arts.docs["index.md"]).toContain("Connect stoa");
    for (const slug of ["claude-code", "cursor", "vscode", "windsurf", "kiro", "openclaw", "hermes",
      "amazon-quick", "chatgpt", "claude-ai"]) {
      expect(arts.docs[`${slug}.md`], `${slug}.md missing`).toBeTruthy();
    }
    expect(arts.skill).toContain("name: stoa-knowledge-base");
    expect(JSON.parse(arts.serverJson).name).toContain("stoa");
  });

  it("injects the manifest's tool facts into the skill (derived, not hardcoded)", () => {
    // Every tool name from the manifest must appear in the generated tools reference.
    for (const t of M.tools) expect(arts.toolsReference).toContain(t.name);
  });

  it("skill body stays under 500 lines (progressive-disclosure budget)", () => {
    expect(arts.skill.split("\n").length).toBeLessThan(500);
  });

  it("no artifact embeds a token or a bearer secret (security invariant)", () => {
    const all = [arts.skill, arts.serverJson, arts.toolsReference, ...Object.values(arts.docs)].join("\n");
    expect(all).not.toContain("stoa_pat_");
    // docs may say the WORDS 'Authorization: Bearer <PAT>' as a template, but never a real token.
    expect(all).not.toMatch(/Bearer stoa_pat_[A-Za-z0-9]/);
  });

  it("OAuth-only client docs never tell the user to paste a PAT", () => {
    expect(arts.docs["chatgpt.md"].toLowerCase()).toContain("oauth");
    expect(arts.docs["chatgpt.md"]).not.toMatch(/paste .*(pat|token).*header/i);
  });

  it("every client doc has a 'Before you start' block answering where URL + token come from", () => {
    for (const slug of ["claude-code", "cursor", "vscode", "windsurf", "kiro", "openclaw", "hermes",
      "amazon-quick", "chatgpt", "claude-ai"]) {
      const doc = arts.docs[`${slug}.md`];
      expect(doc, `${slug} missing Before you start`).toContain("## Before you start");
      expect(doc, `${slug} missing host guidance`).toContain("Your stoa host URL");
      // A concrete illustrative endpoint shape so a first-timer sees exactly what to assemble.
      expect(doc, `${slug} missing /mcp endpoint example`).toContain("`https://<your-stoa-host>/mcp`");
    }
  });

  it("PAT-first docs point at Settings → Access tokens; OAuth-first docs say browser consent (no manual token)", () => {
    // Claude Code (PAT-first) tells you where to mint the token.
    expect(arts.docs["claude-code.md"]).toContain("Settings → Access tokens");
    expect(arts.docs["claude-code.md"]).toContain("**write** scope");
    // ChatGPT (OAuth-first) must NOT tell the user to mint/paste a token in Before you start.
    expect(arts.docs["chatgpt.md"]).toContain("No token to paste");
    expect(arts.docs["chatgpt.md"]).not.toContain("Settings → Access tokens");
    // Amazon Quick is PAT-first (authMethods[0] === 'pat'): its Remote-MCP dialog authenticates by a
    // static `Authorization: Bearer <PAT>` header the user pastes, so its doc DOES tell you where to
    // mint the token (unlike the OAuth-consent clients) — the token bullet follows the primary method.
    expect(arts.docs["amazon-quick.md"]).toContain("Settings → Access tokens");
    expect(arts.docs["amazon-quick.md"]).not.toContain("No token to paste");
  });

  it("every client doc has a 'Verify it connected' section", () => {
    for (const slug of ["claude-code", "cursor", "vscode", "windsurf", "kiro", "openclaw", "hermes",
      "amazon-quick", "chatgpt", "claude-ai"]) {
      expect(arts.docs[`${slug}.md`], `${slug} missing verify section`).toContain("## Verify it connected");
    }
  });

  it("no doc leaves a dangling 'OAuth is also available' dead teaser", () => {
    for (const doc of Object.values(arts.docs)) {
      // The old bare teaser named OAuth with zero next steps; the softened line always points somewhere.
      expect(doc).not.toContain("OAuth is also available.");
    }
    // The PAT-first note is non-dangling: it points at the in-app gallery.
    expect(arts.docs["claude-code.md"]).toContain("/connect gallery");
  });

  it("VS Code doc uses the inputs secret prompt, never a raw PAT placeholder in the header", () => {
    const doc = arts.docs["vscode.md"];
    expect(doc).toContain('"id": "stoa-pat"');
    expect(doc).toContain("${input:stoa-pat}");
    // The header must reference the input, not carry the raw <YOUR-STOA-PAT> placeholder.
    expect(doc).not.toContain("Bearer <YOUR-STOA-PAT>");
  });

  it("no doc uses a wrong-direction 'below' locator pointing at now-above content", () => {
    // 'Before you start' moved URL/config ABOVE the Steps, so caveats/steps must not say the URL,
    // one-click link, or config is 'below'. (A genuine 'below' — the skill's tools table — lives in
    // the skill, not these client docs.) Guards against the round-2 locator-rot regression.
    for (const [slug, doc] of Object.entries(arts.docs)) {
      for (const phrase of ["URL below", "link below", "config below", "config file above", "link above"]) {
        expect(doc.includes(phrase), `${slug} has stale locator "${phrase}"`).toBe(false);
      }
    }
  });

  it("Cursor's type-field caveat is reconciled, not self-contradictory", () => {
    const doc = arts.docs["cursor.md"];
    // The file form omits type; the deeplink form includes type:http — the caveat must say BOTH,
    // not the old bare "no type field" that contradicted the deeplink's {type:"http"} payload.
    expect(doc).toContain("no `type` field");
    expect(doc).toContain('`type: "http"`');
    expect(doc).toContain("both are valid");
  });

  it("docOnly caveats STILL land in the generated docs (they're correct for a static reader)", () => {
    // FIX 2: the wizard/dialog filter docOnly caveats out IN-APP, but the generated docs keep them —
    // "the one-click link is illustrative — use the in-app /connect gallery button" is right for
    // someone reading the static doc who is NOT already in the gallery.
    expect(arts.docs["cursor.md"]).toContain("illustrative");
    expect(arts.docs["cursor.md"]).toContain("in-app /connect gallery");
    expect(arts.docs["vscode.md"]).toContain("illustrative");
    expect(arts.docs["vscode.md"]).toContain("in-app /connect gallery");
  });

  it("openclaw doc emits the `transport` key (not `type`) — the deprecated-sse footgun fix", () => {
    const doc = arts.docs["openclaw.md"];
    expect(doc).toContain('"transport": "streamable-http"');
    expect(doc).not.toContain('"type": "streamable-http"');
  });
});

describe("hardening — no silent-broken markdown/YAML", () => {
  const arts = buildArtifacts(M);

  it("escapes '|' in table cells so a pipe-bearing description can't add a phantom column", () => {
    // Synthetic manifest whose tool description + error strings + param note all contain a raw pipe.
    const synthetic = {
      tools: [
        {
          name: "stoa_ask",
          description: "read | write | a|b prose pipe",
          read_only: true,
          params: { q: { type: "string", required: true, description: "one|two" } },
        },
      ],
      errors: [{ error: "a | b happened", next_step: "do x | then y" }],
    };
    const arts = buildArtifacts(synthetic as any);

    // The tools SUMMARY row (in the skill) must escape the pipes and keep the 4-separator shape
    // (| Tool | Access | Purpose |).
    const skillRow = arts.skill.split("\n").find((l) => l.includes("stoa_ask") && l.includes("prose pipe"))!;
    expect(skillRow, "tools summary row not found").toBeTruthy();
    expect(skillRow).toContain("read \\| write \\| a\\|b prose pipe");
    expect(columnSeparators(skillRow)).toBe(4);

    // The error table row: | If stoa says… | Do this | → 3 separators.
    const errRow = arts.skill.split("\n").find((l) => l.includes("a \\| b happened"))!;
    expect(errRow, "error row not escaped").toBeTruthy();
    expect(errRow).toContain("do x \\| then y");
    expect(columnSeparators(errRow)).toBe(3);

    // The tools-reference param Notes cell: | Param | Type | Required | Notes | → 5 separators.
    const paramRow = arts.toolsReference.split("\n").find((l) => l.includes("one\\|two"))!;
    expect(paramRow, "param note not escaped").toBeTruthy();
    expect(columnSeparators(paramRow)).toBe(5);
  });

  it("doubles apostrophes in the single-quoted YAML description (valid YAML, not truncated)", () => {
    // A single apostrophe inside a single-quoted YAML scalar must be written as '' or the value
    // silently truncates at the apostrophe. Prove the doubling on an apostrophe-bearing description.
    const fm = renderFrontmatter({ name: "x", description: "what I've saved & don't lose" });
    // The rendered line keeps its outer quotes and doubles every inner apostrophe.
    expect(fm).toContain("description: 'what I''ve saved & don''t lose'");
    expect(fm).not.toContain("I've saved"); // the raw single-apostrophe form must NOT appear

    // A minimal single-quoted-YAML reader (no YAML dep): strip the outer quotes, un-double ''.
    const line = fm.split("\n").find((l) => l.startsWith("description: "))!;
    const inner = line.slice("description: ".length);
    expect(inner.startsWith("'") && inner.endsWith("'")).toBe(true);
    const decoded = inner.slice(1, -1).replaceAll("''", "'");
    expect(decoded).toBe("what I've saved & don't lose");

    // And the real skill frontmatter still round-trips (its description has no apostrophe today,
    // but the reader proves the emitted quoting is well-formed).
    const skillDesc = arts.skill
      .split("\n")
      .find((l) => l.startsWith("description: "))!
      .slice("description: ".length);
    expect(skillDesc.startsWith("'") && skillDesc.endsWith("'")).toBe(true);
    expect(skillDesc.slice(1, -1).replaceAll("''", "'")).toContain("Use when the user wants");
  });
});

describe("stoa.skill.md conforms to the agentskills.io / Anthropic Agent-Skills standard", () => {
  // Read the COMMITTED canonical artifact (the ONE file every client imports) and parse its YAML
  // frontmatter with a minimal single-quoted-scalar reader (no YAML dep) — the same shape the
  // generator emits. This is the "conform to the standard, don't diverge" CI gate: it fails if the
  // skill ever drifts out of the portable 6-field core Anthropic + agentskills.io enforce.
  const here = dirname(fileURLToPath(import.meta.url));
  const skillMd = readFileSync(join(here, "..", "..", "docs", "connect", "stoa.skill.md"), "utf8");

  function frontmatter(md: string): Record<string, string> {
    const m = md.match(/^---\n([\s\S]*?)\n---/);
    expect(m, "SKILL.md must open with a --- YAML frontmatter block").toBeTruthy();
    const out: Record<string, string> = {};
    for (const line of m![1].split("\n")) {
      const kv = line.match(/^([A-Za-z0-9_-]+):\s*(.*)$/);
      if (!kv) continue;
      let val = kv[2].trim();
      // Un-quote a single-quoted scalar, un-doubling '' → ' (the generator's escaping).
      if (val.startsWith("'") && val.endsWith("'")) val = val.slice(1, -1).replaceAll("''", "'");
      out[kv[1]] = val;
    }
    return out;
  }

  const fm = frontmatter(skillMd);
  const RESERVED = ["anthropic", "claude"]; // reserved words a skill name must not contain
  const XML_TAG = /<[^>]+>/; // any XML/HTML tag is disallowed in name + description

  it("`name` is present, ≤64 chars, lowercase-alphanumeric-and-single-hyphens (no lead/trail/double hyphen)", () => {
    expect(fm.name, "name missing").toBeTruthy();
    expect(fm.name.length).toBeLessThanOrEqual(64);
    // lowercase alphanumerics separated by single hyphens; no leading/trailing/consecutive hyphens.
    expect(fm.name).toMatch(/^[a-z0-9]+(?:-[a-z0-9]+)*$/);
  });

  it("`name` contains no reserved words (anthropic/claude) and no XML tags", () => {
    for (const word of RESERVED) {
      expect(fm.name.toLowerCase().includes(word), `name must not contain "${word}"`).toBe(false);
    }
    expect(XML_TAG.test(fm.name)).toBe(false);
  });

  it("`description` is present, non-empty, ≤1024 chars, and has no XML tags", () => {
    expect(fm.description, "description missing").toBeTruthy();
    expect(fm.description.trim().length).toBeGreaterThan(0);
    expect(fm.description.length).toBeLessThanOrEqual(1024);
    expect(XML_TAG.test(fm.description)).toBe(false);
  });
});
