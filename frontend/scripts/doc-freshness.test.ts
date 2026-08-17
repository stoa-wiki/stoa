// Mirror #2 (anti-drift): the committed docs/connect artifacts MUST equal a fresh generation. Edit
// the registry or skill template and forget to regenerate → this goes red. Together with the backend
// manifest mirror (test_mcp_surface_manifest), the code → manifest → docs chain can't silently drift.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { buildArtifacts } from "./gen-connect-docs";
import manifest from "../../docs/connect/mcp-surface.json";

const DIR = join(__dirname, "..", "..", "docs", "connect");
const read = (p: string) => readFileSync(join(DIR, p), "utf8");
// The frontend-owned skill mirror lives under src/ (inside the Docker build context), not docs/.
const readFrontend = (p: string) => readFileSync(join(__dirname, "..", "src", p), "utf8");

describe("committed connect docs are fresh", () => {
  const arts = buildArtifacts(manifest as any);
  it("each client doc matches the generator", () => {
    for (const [name, body] of Object.entries(arts.docs)) {
      expect(read(name), `${name} is stale — run 'npm run gen:connect'`).toBe(body);
    }
  });
  it("the skill + tools-reference + server.json match the generator", () => {
    expect(read("stoa.skill.md")).toBe(arts.skill);
    expect(read("skill/tools-reference.md")).toBe(arts.toolsReference);
    expect(read("server.json").trimEnd()).toBe(arts.serverJson.trimEnd());
  });
  // The frontend-owned skill-body.ts mirror (the deploy-break fix) MUST also match a fresh
  // generation — edit the skill template + forget to regenerate → this goes red, so the in-context
  // copy the app bundles can never silently drift from docs/connect/stoa.skill.md.
  it("the frontend src/connect/generated/skill-body.ts mirror matches the generator", () => {
    expect(
      readFrontend("connect/generated/skill-body.ts"),
      "src/connect/generated/skill-body.ts is stale — run 'npm run gen:connect'",
    ).toBe(arts.skillBodyModule);
  });
  // The frontend-owned tool-surface.ts mirror (the Connect page's "What <client> can do" list) MUST
  // also match a fresh generation — change the MCP tool surface + forget to regenerate → this goes
  // red, so the in-app list can never silently drift from the live manifest.
  it("the frontend src/connect/generated/tool-surface.ts mirror matches the generator", () => {
    expect(
      readFrontend("connect/generated/tool-surface.ts"),
      "src/connect/generated/tool-surface.ts is stale — run 'npm run gen:connect'",
    ).toBe(arts.toolSurfaceModule);
  });
});
