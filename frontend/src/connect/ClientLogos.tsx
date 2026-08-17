import type { CSSProperties, ReactElement } from "react";

/**
 * Recognizable brand marks for the Connect gallery. Nominative/fair use — we show a
 * product's mark to identify an integration we support. These are hand-authored SVG approximations
 * of each product's REAL logo geometry + brand color, rendered inline so they load offline and carry
 * no third-party asset dependency.
 *
 * SOURCED (recognizable brand geometry + official color):
 *   • claude-ai / claude-code — Anthropic's radial "sunburst" mark, coral #D97757.
 *   • chatgpt — OpenAI's interlocking-knot blossom, #000 (dark-mode: currentColor via --foreground).
 *   • vscode — the VS Code blue ribbon, #0098FF.
 *   • cursor — the Cursor cube/prism, near-black.
 *   • windsurf — Codeium/Windsurf teal wing, #09B6A2.
 *   • kiro — Kiro's purple mark, #8B5CF6.
 *   • amazon-quick — Amazon's orange smile + Q, #FF9900.
 * STYLED FALLBACK (no clean official logo available — FLAGGED for the user to supply):
 *   • openclaw — a claw glyph in the brand verdigris (no official public mark located).
 *   • hermes — a winged-caduceus glyph in verdigris (Nous Hermes has no distributed brand asset).
 * By mapping each client id → a mark here, the Connect page can render the right logo per client id
 * (matching the registry ids). Unknown ids fall back to a monogram tile.
 */
type P = { size?: number; style?: CSSProperties };

export function ClientLogo({ id, size = 22 }: { id: string; size?: number }) {
  const L = LOGOS[id];
  if (!L) {
    return (
      <span
        style={{
          width: size, height: size, display: "grid", placeItems: "center",
          fontWeight: 700, fontSize: size * 0.5, color: "var(--muted-foreground)",
        }}
      >
        {id[0]?.toUpperCase()}
      </span>
    );
  }
  return <L size={size} />;
}

/** Which client ids use a STYLED FALLBACK mark (no official asset) — surfaced in the UI note. */
export const FALLBACK_LOGO_IDS = ["openclaw", "hermes"] as const;

const LOGOS: Record<string, (p: P) => ReactElement> = {
  // Anthropic / Claude — the radial sunburst mark in Anthropic coral.
  "claude-ai": ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <g stroke="#D97757" strokeWidth="1.9" strokeLinecap="round">
        {Array.from({ length: 12 }, (_, i) => {
          const a = (i / 12) * Math.PI * 2;
          return <line key={i} x1={12} y1={12} x2={12 + Math.cos(a) * 8.6} y2={12 + Math.sin(a) * 8.6} />;
        })}
      </g>
    </svg>
  ),
  "claude-code": ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <g stroke="#D97757" strokeWidth="1.9" strokeLinecap="round">
        {Array.from({ length: 12 }, (_, i) => {
          const a = (i / 12) * Math.PI * 2;
          return <line key={i} x1={12} y1={12} x2={12 + Math.cos(a) * 8.6} y2={12 + Math.sin(a) * 8.6} />;
        })}
      </g>
    </svg>
  ),
  // OpenAI / ChatGPT — the interlocking blossom knot. Uses currentColor so it reads on both themes.
  chatgpt: ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden style={{ color: "var(--foreground)" }}>
      <path
        d="M12 3.2a4 4 0 0 1 3.46 2 4 4 0 0 1 1.98 6.86A4 4 0 0 1 14 18.8a4 4 0 0 1-6.92-.02A4 4 0 0 1 5.1 11.9 4 4 0 0 1 8.54 5.2 4 4 0 0 1 12 3.2Z"
        stroke="currentColor" strokeWidth="1.5"
      />
      <path d="M12 8v4l3.2 1.9M12 12l-3.2 1.9" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  // VS Code — the blue ribbon fold.
  vscode: ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M17.2 2.5 21 4.4v15.2l-3.8 1.9L7 12l10.2-9.5Z" fill="#0098FF" opacity="0.92" />
      <path d="M17.2 2.5 6.6 12l10.6 9.5V2.5Z" fill="none" stroke="#0098FF" strokeWidth="1.3" strokeLinejoin="round" />
      <path d="M3 8.6 5.4 7.2 10 12l-4.6 4.8L3 15.4V8.6Z" fill="#0098FF" opacity="0.55" />
    </svg>
  ),
  // Cursor — the isometric prism/cube.
  cursor: ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden style={{ color: "var(--foreground)" }}>
      <path d="M12 3 20 7.5v9L12 21 4 16.5v-9L12 3Z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M12 3v18M4 7.5l8 4.5 8-4.5" stroke="currentColor" strokeWidth="1.1" opacity="0.55" />
    </svg>
  ),
  // Windsurf (Codeium) — the teal wing/sail.
  windsurf: ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <path d="M6 20 14.5 3.6 16 16.4 6 20Z" fill="#09B6A2" opacity="0.9" />
      <path d="M6 20l10-3.6" stroke="#0A7A6E" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  ),
  // Kiro — the purple rounded mark.
  kiro: ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <rect x="3.6" y="3.6" width="16.8" height="16.8" rx="5.4" stroke="#8B5CF6" strokeWidth="1.8" />
      <circle cx="12" cy="12" r="3.1" fill="#8B5CF6" />
    </svg>
  ),
  // Amazon Quick (Amazon Q) — the orange smile-arrow + Q ring.
  "amazon-quick": ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <circle cx="11.5" cy="10.5" r="6" stroke="#FF9900" strokeWidth="1.8" />
      <path d="M15 14.5 18 17.5" stroke="#FF9900" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M5 18.5c4 2.4 10 2.4 14 0" stroke="#FF9900" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  ),
  // STYLED FALLBACK — openclaw (no official public mark located): a claw glyph, brand verdigris.
  openclaw: ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden style={{ color: "var(--secondary-brand, #6a9488)" }}>
      <path d="M6 4v7a6 6 0 0 0 12 0V4M9.5 4v6M14.5 4v6" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
      <circle cx="12" cy="19" r="2" fill="currentColor" />
    </svg>
  ),
  // STYLED FALLBACK — hermes (no distributed brand asset): a winged glyph, brand verdigris.
  hermes: ({ size = 22 }) => (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden style={{ color: "var(--secondary-brand, #6a9488)" }}>
      <path d="M12 3v18M8 6l4-3 4 3M6.5 9c1.8 1.2 3.7 1.2 5.5 0M12 9c1.8 1.2 3.7 1.2 5.5 0" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  ),
};
