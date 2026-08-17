// Generator: registry + committed MCP surface manifest → docs/connect/*.md + the portable SKILL.md
// + its reference files + server.json. Run via `npm run gen:connect`. Generated output is committed;
// the doc-freshness mirror test fails if it drifts. Humans own judgment (skill-template.ts
// + registry caveats); code owns tool-facts (the manifest).
import { writeFileSync, mkdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { CLIENTS } from "../src/connect/registry";
import { renderConfigFile, renderCliCommand, renderDeeplink } from "../src/connect/render";
import { caveatText, type ClientEntry } from "../src/connect/types";
import { SKILL_BODY, SKILL_FRONTMATTER } from "./skill-template";

interface ToolSpec {
  name: string;
  description: string;
  read_only: boolean;
  params?: Record<string, { type: string; required?: boolean; description?: string }>;
}
interface Manifest {
  tools: ToolSpec[];
  errors: { error: string; next_step: string }[];
}
export interface Artifacts {
  docs: Record<string, string>;
  skill: string;
  toolsReference: string;
  serverJson: string;
  // The `skill` markdown wrapped as a frontend-owned TS module (see renderSkillBodyModule). Written to
  // src/connect/generated/skill-body.ts so skill.ts can import the skill body from INSIDE the frontend
  // build context — the Docker frontend build has no repo-root docs/, so the old `?raw` import broke it.
  skillBodyModule: string;
  // The 5-tool MCP surface as a frontend-owned TS module (see renderToolSurfaceModule). Written to
  // src/connect/generated/tool-surface.ts so the Connect page's "What X can do with stoa" list is
  // DERIVED from the live manifest (name + one-line summary + read/write), never hand-maintained —
  // same in-build-context reason as skill-body.ts (the frontend Docker build has no repo-root docs/).
  toolSurfaceModule: string;
}

const PLACEHOLDER = "https://YOUR-STOA-HOST";
const ENDPOINT = `${PLACEHOLDER}/mcp`;
const PAT_PLACEHOLDER = "<YOUR-STOA-PAT>";
const FENCE = "```"; // a literal markdown code fence — kept as a constant to dodge backtick-in-template pain

/** A fenced code block with real newlines + real ``` fences. */
function fence(lang: string, body: string): string {
  return `${FENCE}${lang}\n${body}\n${FENCE}`;
}

/**
 * Prepare an arbitrary string for a markdown table CELL: collapse newlines to spaces AND escape
 * pipes (`|` → `\|`), so a value containing a pipe (e.g. "read | write") can't silently open a
 * phantom column. Every value routed into a table cell MUST pass through here.
 */
function cell(s: string): string {
  return s.replace(/\r?\n/g, " ").replaceAll("|", "\\|").trim();
}

function toolsMarkdown(m: Manifest): string {
  const lines = ["| Tool | Access | Purpose |", "|---|---|---|"];
  for (const t of m.tools) {
    lines.push(`| \`${t.name}\` | ${t.read_only ? "read" : "write"} | ${cell(t.description)} |`);
  }
  return lines.join("\n");
}

function toolsReferenceMarkdown(m: Manifest): string {
  const out = [
    "# stoa MCP tools — reference",
    "",
    "> Generated from the live tool surface (docs/connect/mcp-surface.json). Do not hand-edit.",
    "",
  ];
  for (const t of m.tools) {
    out.push(`## \`${t.name}\` (${t.read_only ? "read-only" : "write"})`, "", t.description, "");
    const params = Object.entries(t.params ?? {});
    if (params.length) {
      out.push("| Param | Type | Required | Notes |", "|---|---|---|---|");
      for (const [name, spec] of params) {
        out.push(`| \`${name}\` | ${spec.type} | ${spec.required ? "yes" : "no"} | ${cell(spec.description || "")} |`);
      }
      out.push("");
    }
  }
  return out.join("\n");
}

function errorsMarkdown(m: Manifest): string {
  const lines = ["| If stoa says… | Do this |", "|---|---|"];
  for (const e of m.errors) lines.push(`| ${cell(e.error)} | ${cell(e.next_step)} |`);
  return lines.join("\n");
}

// Emit the skill's YAML frontmatter. The description is SINGLE-quoted because it contains `: `
// (colon-space) and double-quotes, which would break a plain YAML scalar. A single-quoted YAML
// scalar escapes an apostrophe by DOUBLING it ('' → '), so a description gaining an apostrophe
// (e.g. "what I've saved") stays valid instead of silently truncating at the quote.
export function renderFrontmatter(fm: { name: string; description: string }): string {
  const description = fm.description.replaceAll("'", "''");
  return [
    "---",
    `name: ${fm.name}`,
    `description: '${description}'`,
    "---",
    "",
    "",
  ].join("\n");
}

function buildSkill(m: Manifest): string {
  const body = SKILL_BODY
    .replace("{{TOOLS_TABLE}}", toolsMarkdown(m))
    .replace("{{ERROR_TABLE}}", errorsMarkdown(m));
  return renderFrontmatter(SKILL_FRONTMATTER) + body;
}

function clientConfigBlock(c: ClientEntry): string {
  const parts: string[] = [];
  for (const inst of c.install) {
    if (inst.kind === "cli-command") {
      parts.push(fence("bash", renderCliCommand(inst.template, { url: ENDPOINT, pat: PAT_PLACEHOLDER })));
    } else if (inst.kind === "config-file") {
      const rendered = renderConfigFile(inst, { name: "stoa", url: ENDPOINT, pat: PAT_PLACEHOLDER });
      parts.push(`\`${inst.path}\`:\n\n${fence(inst.format, rendered)}`);
    } else if (inst.kind === "deeplink") {
      const link = renderDeeplink(inst, { name: "stoa", url: ENDPOINT });
      parts.push(`One-click: \`${link}\`\n\n(then paste your token when the client asks — it is never placed in the link).`);
    } else {
      parts.push(inst.steps.map((s, i) => `${i + 1}. ${s}`).join("\n"));
    }
  }
  return parts.join("\n\n");
}

// The auth line: OAuth-first clients can't paste a token; PAT clients get a non-dangling note that
// OAuth is also an option (pointed at the in-app gallery, never left as a bare "also available").
function authLine(c: ClientEntry): string {
  if (c.authMethods[0] === "oauth") {
    return "Connect via **OAuth** — a browser sign-in/consent (stoa's authorization server). This client cannot accept a pasted token.";
  }
  const base = "Connect with a **Personal Access Token (PAT)** pasted as an `Authorization: Bearer` header.";
  return c.authMethods.includes("oauth")
    ? base + " (OAuth browser sign-in also works once stoa's authorization server is enabled — the in-app /connect gallery walks you through it.)"
    : base;
}

// Answer "where do my URL + token come from" right up front, so the user never has to hunt
// in the skill's error table. Shape depends on the client's auth: PAT clients mint a token; OAuth
// clients grant access in the browser (no manual token); cloud clients also need a public HTTPS URL.
function beforeYouStart(c: ClientEntry): string {
  const publicUrl = c.reachability === "public-only";
  const hostBullet = publicUrl
    ? "- **Your stoa host URL** — the address you open stoa at, plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`. Because this client connects from the vendor's cloud, stoa must be reachable at a **public HTTPS URL** (not localhost)."
    : "- **Your stoa host URL** — the address you open stoa at (your deployment's public URL; self-hosted: your instance's URL), plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`.";
  // The token bullet follows the client's PRIMARY auth (authMethods[0]) so it never contradicts the
  // auth line / caveats: OAuth-first clients grant access in the browser (no token to paste, even if
  // they technically also support a PAT); PAT-first clients mint a token.
  const tokenBullet = c.authMethods[0] === "oauth"
    ? "- **No token to paste** — this client authorizes through the browser consent screen when you connect. Grant **write** access there if you'll add documents."
    : "- **A token** — mint one in stoa → **Settings → Access tokens**. Pick **write** scope if you'll add documents; **read** is enough for asking.";
  return `## Before you start\nYou need:\n${hostBullet}\n${tokenBullet}\n`;
}

function clientDoc(c: ClientEntry): string {
  const auth = authLine(c);
  const reach = c.reachability === "public-only"
    ? "\n> ⚠️ This client connects from the vendor's cloud, so your stoa must be reachable at a **public HTTPS URL** (not localhost).\n"
    : "";
  // The docs emit EVERY caveat, `docOnly` ones included — they're written to be correct for a static
  // reader (e.g. "the one-click link is illustrative — use the in-app gallery button"). Only the live
  // in-app surfaces (wizard/dialog) filter docOnly out; here we render the full set via caveatText().
  const caveats = c.caveats.length
    ? "\n## Good to know\n" + c.caveats.map((x) => `- ${caveatText(x)}`).join("\n") + "\n"
    : "";
  const tool = c.toolLimitNote ? `- ${c.toolLimitNote}\n` : "";
  return `# Connect stoa to ${c.name}

${auth}
${reach}
${beforeYouStart(c)}
## Steps

${clientConfigBlock(c)}
${caveats}${tool}
## Verify it connected
Ask ${c.name} to list your stoa brains, or list its tools — you should see the 5 \`stoa_\` tools
(\`stoa_ask\`, \`stoa_list_brains\`, …). Then ask a question you know the answer to; a cited answer means
you're wired up.

## Get the most out of stoa
Install the stoa skill (\`stoa.skill.md\`) if ${c.name} supports agentskills.io skills — it teaches ${c.name}
to cite sources, never self-extract files, and treat staged writes correctly. Otherwise, the same guidance
is in the skill file for you to read.
`;
}

function indexDoc(): string {
  const rows = CLIENTS.map((c) => `- [${c.name}](./${c.docSlug}.md) — ${c.category}`).join("\n");
  return `# Connect stoa to your tools

stoa speaks the Model Context Protocol (MCP), so it plugs into the agent clients you already use.
Pick yours:

${rows}

Every client connects to the same stoa MCP endpoint (\`${ENDPOINT}\` — the gallery in the app fills in
your real URL + a fresh token). Two auth styles: paste-a-token clients use an \`Authorization: Bearer\`
header; OAuth-only clients (ChatGPT, Claude.ai) sign in through the browser.
`;
}

function serverJson(): string {
  return JSON.stringify(
    {
      $schema: "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
      name: "com.stoa.wiki/stoa",
      description: "stoa — a personal knowledge base: cited answers from a maintained knowledge graph.",
      version: "0.1.0",
      remotes: [
        {
          type: "streamable-http",
          url: ENDPOINT,
          headers: [{ name: "Authorization", description: "stoa PAT (Bearer)", isRequired: true, isSecret: true }],
        },
      ],
    },
    null,
    2,
  );
}

// A concise one-line summary for the Connect page's tool surface: the FIRST sentence of the tool's
// manifest description (the manifest's long descriptions pack usage guidance for the SKILL; the UI
// list wants a single glanceable line). Splits on the first sentence terminator, collapses internal
// whitespace/newlines, and trims. Falls back to the whole (collapsed) description if there's no
// terminator. This is derivation, not a second source of truth — the words still come from the manifest.
export function toolSummary(description: string): string {
  const collapsed = description.replace(/\s+/g, " ").trim();
  const m = collapsed.match(/^(.*?[.!?])(\s|$)/);
  return (m ? m[1] : collapsed).trim();
}

// Wrap the 5-tool MCP surface as a frontend-owned TS source module — the SAME in-build-context pattern
// as renderSkillBodyModule (the frontend Docker build has no repo-root docs/, so the Connect page can't
// read the manifest JSON at build time). Emits `{ name, summary, readOnly }[]` in manifest order, so
// the "What <client> can do with stoa" list is derived from the live tool surface + guarded by the
// doc-freshness mirror test — never hand-maintained (previously hardcoded).
export function renderToolSurfaceModule(m: Manifest): string {
  const tools = m.tools.map((t) => ({ name: t.name, summary: toolSummary(t.description), readOnly: t.read_only }));
  return [
    "// GENERATED by gen-connect-docs — do not edit; run ./scripts/gen-connect.sh.",
    "// The 5-tool MCP surface (name + one-line summary + read/write), derived from the live manifest",
    "// (docs/connect/mcp-surface.json). Bundled inside the frontend build context so the Docker build",
    "// resolves it without reaching up to repo-root docs/. Guarded by the doc-freshness mirror test.",
    "export interface ToolSurfaceEntry { name: string; summary: string; readOnly: boolean; }",
    `export const MCP_TOOL_SURFACE: ToolSurfaceEntry[] = ${JSON.stringify(tools, null, 2)};`,
    "",
  ].join("\n");
}

// Wrap the skill markdown as a frontend-owned TS source module. The body is emitted with
// JSON.stringify so it's a safe TS string literal regardless of the markdown's content (backticks,
// `${...}`, quotes, newlines all survive) — no escaping pitfalls. `skill.ts` imports STOA_SKILL_BODY
// from here instead of the out-of-context `../../../docs/connect/stoa.skill.md?raw`, so the frontend
// Docker build (a frontend-only context, no repo-root docs/) resolves it. It's a MIRROR of
// docs/connect/stoa.skill.md, kept in sync by the generator + guarded by the doc-freshness test.
export function renderSkillBodyModule(skill: string): string {
  return [
    "// GENERATED by gen-connect-docs — do not edit; run ./scripts/gen-connect.sh.",
    "// Mirror of docs/connect/stoa.skill.md, kept inside the frontend build context so the Docker",
    "// build resolves it (the frontend-only build context has no repo-root docs/).",
    `export const STOA_SKILL_BODY = ${JSON.stringify(skill)};`,
    "",
  ].join("\n");
}

export function buildArtifacts(m: Manifest): Artifacts {
  const docs: Record<string, string> = { "index.md": indexDoc() };
  for (const c of CLIENTS) docs[`${c.docSlug}.md`] = clientDoc(c);
  const skill = buildSkill(m);
  return {
    docs,
    skill,
    toolsReference: toolsReferenceMarkdown(m),
    serverJson: serverJson(),
    skillBodyModule: renderSkillBodyModule(skill),
    toolSurfaceModule: renderToolSurfaceModule(m),
  };
}

function writeAll(): void {
  const here = dirname(fileURLToPath(import.meta.url));
  const outDir = join(here, "..", "..", "docs", "connect");
  const skillDir = join(outDir, "skill");
  mkdirSync(skillDir, { recursive: true });
  const manifest = JSON.parse(readFileSync(join(outDir, "mcp-surface.json"), "utf8")) as Manifest;
  const arts = buildArtifacts(manifest);
  for (const [name, body] of Object.entries(arts.docs)) writeFileSync(join(outDir, name), body);
  writeFileSync(join(outDir, "stoa.skill.md"), arts.skill);
  writeFileSync(join(skillDir, "tools-reference.md"), arts.toolsReference);
  writeFileSync(join(outDir, "server.json"), arts.serverJson + "\n");
  // Also emit the frontend-owned mirror of the skill body INSIDE the build context (src/), so the
  // Docker frontend build resolves the skill without reaching up to repo-root docs/ (the deploy-break fix).
  const genDir = join(here, "..", "src", "connect", "generated");
  mkdirSync(genDir, { recursive: true });
  writeFileSync(join(genDir, "skill-body.ts"), arts.skillBodyModule);
  writeFileSync(join(genDir, "tool-surface.ts"), arts.toolSurfaceModule);
  console.log(
    `Wrote ${Object.keys(arts.docs).length + 3} connect artifacts to docs/connect/ ` +
    `+ src/connect/generated/{skill-body,tool-surface}.ts`,
  );
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) writeAll();
