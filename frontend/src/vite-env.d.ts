// Minimal ambient declaration for Vite's `?raw` import suffix (Vite loads the file as a string).
// The full set lives in vite/client.d.ts, but this project's tsconfig pins `types` to just
// vitest/jest-dom, so we declare only what we use — the SkillCallout reads the committed
// docs/connect/stoa.skill.md as a raw string (one source, no drift).
declare module "*?raw" {
  const content: string;
  export default content;
}
