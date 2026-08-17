// The ONE canonical stoa Skill descriptor. Conform-don't-fork: stoa ships a single
// standard agentskills.io / Anthropic Agent-Skills SKILL.md — the SAME file everyone imports — and
// this module just points the UI at it. The body comes from a GENERATED frontend-owned mirror
// (src/connect/generated/skill-body.ts, emitted by gen-connect-docs alongside docs/connect/
// stoa.skill.md and guarded byte-for-byte by the doc-freshness test) rather than a `?raw` import of
// the repo-root docs/ file — because the frontend Docker build uses a frontend-only context with no
// repo-root docs/, so the old `../../../docs/...?raw` import failed the container build (the deploy
// break). The mirror keeps "one source, no drift": it's regenerated from the same skill template.
import { STOA_SKILL_BODY } from "./generated/skill-body";

export interface Skill {
  id: string; // == the SKILL.md `name` slug
  name: string; // human label for the callout
  summary: string; // one line: what it teaches the agent
  artifactPath: string; // the ONE file, repo-relative; imported everywhere as-is
  body: string; // the SKILL.md text, from the committed artifact (no second copy)
}

export const STOA_SKILL: Skill = {
  id: "stoa-knowledge-base",
  name: "Use stoa well",
  summary:
    "Teaches your agent to use stoa properly — cite its sources, never mangle your files, and treat staged writes as pending review.",
  artifactPath: "docs/connect/stoa.skill.md",
  body: STOA_SKILL_BODY,
};

// Grouped-gesture import guidance (NOT per-client — deliberate scope call): three short static blurbs
// grounded in the 2026-07-13 skill-import research. The whole point of an open standard is that ONE
// artifact works everywhere, so the only per-client difference is the import GESTURE, not the file.
export const IMPORT_GESTURES: { title: string; detail: string; clients: string }[] = [
  {
    title: "Upload it",
    detail:
      "In the client's Skills settings, add/upload a skill and pick the SKILL.md (e.g. ChatGPT: chatgpt.com/skills → Add New Skill → upload; Claude.ai: Customize → Skills → Upload).",
    clients: "Claude.ai · ChatGPT · Kiro · Amazon Quick",
  },
  {
    title: "Drop it in your skills folder",
    detail:
      "Save it as a skill directory the client reads — e.g. .claude/skills/stoa/SKILL.md or .agents/skills/stoa/SKILL.md.",
    clients: "Claude Code · Cursor · VS Code · Windsurf · hermes",
  },
  {
    title: "Install via CLI / registry",
    detail: "Use the client's skill installer where it has one — e.g. gemini skills install <url>.",
    clients: "Gemini CLI · openclaw · hermes",
  },
];
