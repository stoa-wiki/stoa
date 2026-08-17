/**
 * Presentational helpers for the Storybook "Foundations" catalog. These render the
 * design-system tokens as visual references — swatches, scale rows, etc. They read the
 * live CSS variables, so whatever theme the toolbar selects, they show the true value.
 */
import { tokenMap } from "../tokenMap";

export function Swatch({ cssVar, label, note }: { cssVar: string; label: string; note?: string }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, minWidth: 0 }}>
      <div
        style={{
          height: 56,
          borderRadius: "var(--radius-sm)",
          background: `var(${cssVar})`,
          border: "1px solid var(--border)",
          boxShadow: "inset 0 1px 0 var(--edge-highlight)",
        }}
        aria-hidden
      />
      <div style={{ display: "flex", flexDirection: "column", gap: 1 }}>
        <span style={{ fontSize: 12.5, fontWeight: 600, color: "var(--foreground)" }}>{label}</span>
        <code style={{ fontSize: 11, color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
          {cssVar}
        </code>
        {note ? <span style={{ fontSize: 11, color: "var(--muted-foreground)" }}>{note}</span> : null}
      </div>
    </div>
  );
}

export function SwatchGrid({ vars }: { vars: { cssVar: string; label: string; note?: string }[] }) {
  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))",
        gap: 16,
      }}
    >
      {vars.map((v) => (
        <Swatch key={v.cssVar} {...v} />
      ))}
    </div>
  );
}

export function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section style={{ marginBottom: 34 }}>
      <h3
        style={{
          fontFamily: "var(--font-serif)",
          fontSize: 18,
          fontWeight: 600,
          color: "var(--foreground)",
          margin: "0 0 14px",
        }}
      >
        {title}
      </h3>
      {children}
    </section>
  );
}

/** Group the token map into the Foundations sections by cssVar family. */
export function tokensFor(prefixes: string[]) {
  return tokenMap
    .filter((t) => prefixes.some((p) => t.cssVar === p || t.cssVar.startsWith(p)))
    .map((t) => ({ cssVar: t.cssVar, label: t.role, note: t.proto }));
}
