import { useState } from "react";
import { ChevronDown, Download, Eye, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Block, CopyButton } from "./InstallRenderer";
import { IMPORT_GESTURES, STOA_SKILL } from "./skill";

// The ONE reusable "stoa has a skill" callout. Conform-don't-fork: it surfaces the
// SINGLE canonical standard SKILL.md (docs/connect/stoa.skill.md, read raw via skill.ts) in two
// natural spots — a slim banner on the /connect page and a footer on the wizard result card. Both
// render the SAME inner content (View / Copy / Download the real artifact + grouped-gesture import
// guidance); only the outer framing copy differs by `variant`. No Skills tab, no per-client hint map,
// no forked artifact — the whole point of the open standard is that one file imports everywhere.

// A data-URL "grab the file" download — no backend, no blob lifecycle; the SKILL.md text is inlined.
const downloadHref = `data:text/markdown;charset=utf-8,${encodeURIComponent(STOA_SKILL.body)}`;

// The View / Copy / Download control row + the (togglable) raw SKILL.md view. Shared by both variants.
function SkillControls() {
  const [viewing, setViewing] = useState(false);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button" variant="secondary" size="sm"
          aria-expanded={viewing} onClick={() => setViewing((v) => !v)}
        >
          <Eye className="size-3.5" aria-hidden />
          {viewing ? "Hide" : "View"}
        </Button>
        <CopyButton value={STOA_SKILL.body} />
        {/* data-URL anchor: the natural "grab the file" action — saves the exact standard artifact. */}
        <a
          href={downloadHref} download="SKILL.md"
          className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-accent"
        >
          <Download className="size-3.5" aria-hidden />
          Download SKILL.md
        </a>
      </div>
      {viewing && <Block label="SKILL.md" code={STOA_SKILL.body} />}
    </div>
  );
}

// The grouped-gesture import guidance, behind a "How to import" expander so both variants stay slim.
function ImportGuidance() {
  const [open, setOpen] = useState(false);
  return (
    <div className="space-y-2">
      <Button
        type="button" variant="ghost" size="sm"
        aria-expanded={open} onClick={() => setOpen((v) => !v)}
      >
        <ChevronDown className={`size-3.5 transition-transform ${open ? "rotate-180" : ""}`} aria-hidden />
        How to import
      </Button>
      {open && (
        <ul className="space-y-2">
          {IMPORT_GESTURES.map((g) => (
            <li key={g.title} className="text-xs">
              <span className="font-medium">{g.title}</span>{" "}
              <span className="text-muted-foreground">— {g.clients}</span>
              <p className="text-[11px] text-muted-foreground">{g.detail}</p>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// The framing line — always visible so the user knows the artifact is an OPEN STANDARD (importable
// into any skills-capable client), not a stoa-specific format.
function FramingLine() {
  return (
    <p className="text-[11px] text-muted-foreground">
      It's the standard{" "}
      <a href="https://agentskills.io" className="underline" target="_blank" rel="noreferrer">agentskills.io</a>{" "}
      / Anthropic Agent-Skills format — import it into any skills-capable client.
    </p>
  );
}

export function SkillCallout({ variant }: { variant: "banner" | "footer" }) {
  if (variant === "footer") {
    return (
      <div className="space-y-2 rounded-md border border-dashed p-3">
        <p className="text-xs">
          <span aria-hidden>💡</span> <span className="font-medium">Pairs with the connector:</span> add
          stoa's skill so your agent uses stoa well.
        </p>
        <SkillControls />
        <FramingLine />
        <ImportGuidance />
      </div>
    );
  }

  // "banner" — a warm verdigris skill callout: a soft secondary-brand card with a
  // sparkles tile, the "stoa ships a Skill" line, and the View/Copy/Download controls + our
  // agentskills.io framing. Built on stoa's tokens so it reads on both themes.
  return (
    <div className="space-y-3 rounded-xl border border-secondary-brand/25 bg-secondary-brand-soft p-4">
      <div className="flex items-center gap-3.5">
        <span className="grid size-10 shrink-0 place-items-center rounded-[11px] bg-card text-secondary-brand">
          <Sparkles className="size-5" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[14.5px] font-semibold">
            stoa ships a Skill
            <span className="ml-2 align-[1px] font-mono text-[11px] font-normal text-secondary-brand">{STOA_SKILL.name}</span>
          </p>
          <p className="text-[13px] leading-snug text-muted-foreground">{STOA_SKILL.summary}</p>
        </div>
      </div>
      <SkillControls />
      <FramingLine />
      <ImportGuidance />
    </div>
  );
}
