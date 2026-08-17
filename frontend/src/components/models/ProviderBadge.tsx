const META: Record<string, { name: string; mono: string; bg: string; fg: string; border: string }> = {
  bedrock:   { name: "Bedrock",   mono: "BR", bg: "#2a1d08", fg: "#e8a838", border: "#4a3712" },
  openai:    { name: "OpenAI",    mono: "AI", bg: "#0c2a22", fg: "#3fd6a8", border: "#16493b" },
  anthropic: { name: "Anthropic", mono: "AN", bg: "#2a1410", fg: "#e0a08a", border: "#4a2418" },
  google:    { name: "Google",    mono: "GO", bg: "#111a33", fg: "#7aa2ff", border: "#233567" },
  ollama:    { name: "Ollama",    mono: "OL", bg: "#0b1f33", fg: "#5fa8e6", border: "#1d3a57" },
};

/** A compact provider cue: a brand-colored monogram chip (initials), tooltip = full name. Pass
 *  `logoUrl` to render an official logo image instead — the seam for adding real logos later
 *  without touching call sites. Unknown providers fall back to a neutral chip + the raw key. */
export function ProviderBadge({ provider, logoUrl, className = "" }:
  { provider: string; logoUrl?: string; className?: string }) {
  const m = META[provider];
  const name = m?.name ?? provider;
  const base = "inline-flex items-center justify-center rounded-[5px] text-[11px] font-bold " +
    "size-[22px] shrink-0 " + className;
  if (logoUrl) {
    return <img src={logoUrl} alt={name} title={name} className={base + " object-contain bg-muted"} />;
  }
  return (
    <span title={name} aria-label={name} className={base}
          style={m ? { background: m.bg, color: m.fg, border: `1px solid ${m.border}` }
                    : { background: "hsl(var(--muted))", color: "hsl(var(--muted-foreground))" }}>
      {m?.mono ?? provider.slice(0, 2).toUpperCase()}
    </span>
  );
}
