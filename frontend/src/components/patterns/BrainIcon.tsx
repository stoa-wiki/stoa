import {
  BookText, Compass, FlaskConical, FolderArchive, Lightbulb, Orbit, Puzzle, Target,
  type LucideIcon,
} from "lucide-react";

/**
 * Monochrome brain marks (ported from the design's `BrainIcon.tsx`). Each brain shows an icon in
 * a warm-accent tile — replaces the color emoji the design dropped for the paper-ink palette.
 *
 * The backend `Brain` has no icon/accent field, so we DERIVE both deterministically from the brain
 * id (a stable hash → the same brain always looks the same, and a fresh brain-list reads varied, not
 * uniform). No new backend field needed for a purely cosmetic identity cue.
 */
const BRAIN_ICONS: LucideIcon[] = [Compass, BookText, FolderArchive, FlaskConical, Lightbulb, Target, Orbit, Puzzle];

// Warm-antiquity accents — terracotta + verdigris lead, Mediterranean supporting tones (design).
const BRAIN_ACCENTS = ["#c25c34", "#6a9488", "#c99a4e", "#b184b0", "#7fa86a", "#c98a5e"];

function hash(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return Math.abs(h);
}

export function BrainIcon({ seed, size = 18, tile }: { seed: string; size?: number; tile?: number }) {
  const h = hash(seed || "brain");
  const Icon = BRAIN_ICONS[h % BRAIN_ICONS.length];
  const accent = BRAIN_ACCENTS[h % BRAIN_ACCENTS.length];
  const box = tile ?? size + 16;
  return (
    <span
      className="grid shrink-0 place-items-center"
      style={{
        width: box,
        height: box,
        borderRadius: box * 0.32,
        background: `color-mix(in oklab, ${accent} 16%, var(--surface-2))`,
        color: accent,
        border: `1px solid color-mix(in oklab, ${accent} 30%, transparent)`,
      }}
      aria-hidden
    >
      <Icon size={size} strokeWidth={2} />
    </span>
  );
}
