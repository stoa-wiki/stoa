import {
  CircleDashed, Clock, Combine, Copy, FileText, Info, Replace, Unlink, Waypoints,
} from "lucide-react";
import type { BrainHealthStats, MaintenanceFinding } from "@/api/types";

/**
 * The single home for turning the maintenance engine's machine output into PLAIN ENGLISH,
 * reworked into the calm, informative "brain check-up". This is the whole UX contract:
 *
 *  1. Open-World Assumption (OWA): a missing / isolated / sparse thing is the NORMAL, expected state
 *     as a brain grows — framed as opportunity/worth-knowing, NEVER a defect. No error/problem/broken
 *     language anywhere (a copy test enforces this).
 *  2. A feeling-based `tier` per kind drives WHERE and HOW it surfaces:
 *       worth_deciding — the ONE genuinely-important thing (conflicting facts), surfaced with humility;
 *       worth_a_look   — possible duplicates (merge, or leave them — detected-not-confirmed);
 *       worth_knowing  — calm stats/opportunities (hollow entities, unlinked pages, aging notes).
 *  3. Every kind carries a caveman `explain` one-liner — what it is, and whether it matters.
 *
 * The backend detectors emit stable `kind` enums + jargon-laced `detail` strings ("(vector-similar)",
 * "claim aged > 365d…"). Nothing user-facing should surface that. This module maps every kind to
 * human copy AND builds a plain-language before→after preview from the finding's clean preview
 * fields (subject / related_label), never from the raw detail. If those fields are absent (an older
 * backend), we degrade gracefully to the detail string so the panel still works.
 */

export type MaintenanceKind =
  | "duplicate_node" | "contradiction" | "orphan_page" | "stale_claim" | "dangling_link"
  // empty_entity — a name that was extracted but never accumulated any facts/edges (report-only).
  | "empty_entity"
  // The optional vocabulary-consolidation surface (the type/relation "meaning layer").
  | "duplicate_type" | "duplicate_relation";

/** How the user should FEEL about a finding — the section it lands in + its calm/attentive tone. */
export type HealthTier = "worth_deciding" | "worth_a_look" | "worth_knowing";

export interface KindMeta {
  /** Human group heading. */
  heading: string;
  icon: typeof Copy;
  /** true = proposes a graph change a human approves; false = informational, nothing to apply. */
  actionable: boolean;
  /** The verb naming the change (actionable kinds only). */
  verb?: "Merge" | "Supersede" | "Delete";
  /** One-line plain description of what this kind of finding IS. */
  what: string;
  /** The feeling-based tier — drives the panel section + tone. */
  tier: HealthTier;
  /** A caveman one-liner: what it is + whether it matters. OWA-framed, jargon-free, never a defect. */
  explain: string;
  /** true = applying is REVERSIBLE (soft); false = permanent. undefined for report-only. */
  reversible?: boolean;
}

export const KIND_META: Record<MaintenanceKind, KindMeta> = {
  // ④ worth deciding — the ONE genuinely-important thing (a wrong answer risk), surfaced with humility.
  contradiction: {
    heading: "Facts that seem to disagree",
    icon: Replace,
    actionable: true,
    verb: "Supersede",
    what: "A newer fact and an older one look like they say different things.",
    tier: "worth_deciding",
    explain: "These two look like they disagree — pick which one stoa should trust in answers.",
    reversible: true,
  },
  // ③ worth a look — possible duplicates. Merging wrong is the one thing that causes wrong answers, so
  // it's surfaced gently but clearly. Detected-not-confirmed: merge, or leave them.
  duplicate_node: {
    heading: "Possible duplicate entities",
    icon: Copy,
    actionable: true,
    verb: "Merge",
    what: "Two entities look like the same thing under different names.",
    tier: "worth_a_look",
    explain: "These might be the same thing under two names — merge them, or leave them as they are.",
    reversible: false,
  },
  // The "meaning layer that builds itself" tidies itself; this is the only human touch, and
  // it's OPTIONAL. Quiet, reversible, ignorable — never a call to action.
  duplicate_type: {
    heading: "Look-alike types",
    icon: Combine,
    actionable: true,
    verb: "Merge",
    what: "Two types look like the same idea under different names — merge them, or keep them separate.",
    tier: "worth_a_look",
    explain: "Two of your types look like the same idea — merge them, or keep them separate. You can undo it.",
    reversible: true,   // applies as a reversible alias — you can split them back out any time.
  },
  // ② worth knowing — calm stats/opportunities. OWA: hollow/isolated/aged is NORMAL, never a defect.
  empty_entity: {
    heading: "Entities with no facts yet",
    icon: CircleDashed,
    actionable: false,
    what: "Names stoa has spotted but hasn't learned any facts about yet.",
    tier: "worth_knowing",
    explain: "stoa noticed these names but hasn't learned any facts about them yet — totally normal as a brain grows, nothing to fix.",
  },
  orphan_page: {
    heading: "Unlinked pages",
    icon: FileText,
    actionable: true,   // a Keep-first, de-emphasized Delete stays available — never pushed.
    verb: "Delete",
    what: "Pages that aren't linked from anywhere in your wiki yet.",
    tier: "worth_knowing",
    explain: "Not linked from anywhere in your wiki yet — they're fine and still searchable; linking just makes browsing nicer.",
    reversible: false,
  },
  stale_claim: {
    heading: "Aging or superseded facts",
    icon: Clock,
    actionable: false,
    what: "Older facts stoa keeps for history.",
    tier: "worth_knowing",
    explain: "Older notes stoa keeps around for history — worth a glance, nothing you need to do.",
  },
  dangling_link: {
    heading: "Links waiting on a page",
    icon: Unlink,
    actionable: false,
    what: "Links pointing to a page that hasn't been written yet.",
    tier: "worth_knowing",
    explain: "A link points to a page that isn't written yet — it'll connect itself once that page exists.",
  },
  duplicate_relation: {
    heading: "Look-alike connections",
    icon: Waypoints,
    actionable: false,
    what: "Two kinds of connection look similar.",
    tier: "worth_knowing",
    explain: "Two kinds of connection look similar — nothing to do, just worth knowing as your brain grows.",
  },
};

// The three tiers, top → bottom, ordered by how much they ask of the user: decide → look → know.
export const TIER_ORDER: HealthTier[] = ["worth_deciding", "worth_a_look", "worth_knowing"];

// Order = within-panel display order. Laid out tier-first (deciding → a-look → knowing) so grouping by
// this order already reads calmest-last; within worth_knowing the highest-volume kinds lead.
export const KIND_ORDER: MaintenanceKind[] =
  ["contradiction", "duplicate_node", "duplicate_type",
   "empty_entity", "orphan_page", "stale_claim", "duplicate_relation", "dangling_link"];

const FALLBACK: KindMeta = {
  heading: "Other findings", icon: Info, actionable: false, tier: "worth_knowing",
  what: "", explain: "Something worth knowing about your brain — nothing you need to do.",
};

export function metaFor(kind: string): KindMeta {
  return (KIND_META as Record<string, KindMeta>)[kind] ?? FALLBACK;
}

/** The feeling-based tier for a kind (calmest tier for an unknown kind — never throws). */
export function tierOf(kind: string): HealthTier {
  return metaFor(kind).tier;
}

/** Pluralize a count: `n one` / `n many`. */
function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** The header's glanceable composition line — "117 entities · 200 facts · 43 pages". Calm, positive,
 *  never a grade. Pluralized so a one-source brain doesn't read "1 facts". */
export function compositionLine(stats: BrainHealthStats): string {
  return [
    plural(stats.entities, "entity", "entities"),
    plural(stats.facts, "fact", "facts"),
    plural(stats.pages, "page", "pages"),
  ].join(" · ");
}

/** The calm stat phrase for a "worth knowing" group's collapsed row — count + plain framing, OWA
 *  (opportunity/normal, never defect). `stats` gives empty_entity a positive denominator. */
export function statLabel(kind: string, count: number, stats?: BrainHealthStats | null): string {
  const one = count === 1;
  switch (kind) {
    case "empty_entity":
      if (stats && stats.entities > 0) {
        return one
          ? `1 of ${stats.entities} entities is still just a name`
          : `${count} of ${stats.entities} entities are still just names`;
      }
      return one ? "1 entity is still just a name" : `${count} entities are still just names`;
    case "orphan_page":
      return one ? "1 page isn't linked to anything yet" : `${count} pages aren't linked to anything yet`;
    case "stale_claim":
      return one ? "1 fact is aging or was replaced" : `${count} facts are aging or were replaced`;
    case "dangling_link":
      return one ? "1 link is waiting on a page" : `${count} links are waiting on a page`;
    case "duplicate_relation":
      return one ? "1 connection looks like another" : `${count} connections look alike`;
    default:
      return `${count} ${metaFor(kind).heading.toLowerCase()}`;
  }
}

/** A short, human name for the thing a finding is about — the survivor/dup name, the claim snippet,
 *  or the page path. Falls back to the detail string when the preview field is missing. */
export function subjectOf(f: MaintenanceFinding): string {
  return (f.subject && f.subject.trim()) || f.detail || "this item";
}

/** The plain-English before→after of APPLYING an actionable finding. Two parts so the UI can style
 *  them (e.g. what stays vs what changes). Returns null for report-only kinds (nothing applies). */
export interface Preview {
  /** One-line summary of the consequence. */
  summary: string;
  /** What SURVIVES / is kept (the reassuring half). */
  keeps?: string;
  /** What is REMOVED / changed (the consequential half). */
  changes?: string;
}

export function previewOf(f: MaintenanceFinding): Preview | null {
  const meta = metaFor(f.kind);
  if (!meta.actionable) return null;
  const subject = subjectOf(f);
  const other = (f.related_label && f.related_label.trim()) || "";
  switch (f.kind) {
    case "duplicate_node":
      return {
        summary: other
          ? `Merge “${subject}” into “${other}”.`
          : `Merge “${subject}” into its match.`,
        keeps: other ? `“${other}” stays, and gains ${subject}'s facts and links.` : undefined,
        changes: `“${subject}” is removed.`,
      };
    case "contradiction":
      return {
        summary: "Retire the older, conflicting fact.",
        keeps: `Kept: “${subject}”.`,
        changes: other
          ? `Superseded: “${other}” — it stops showing up in answers.`
          : "The older fact is marked superseded.",
      };
    case "orphan_page":
      return {
        summary: `Delete the page “${subject}”.`,
        changes: `The page “${subject}” is removed from your brain.`,
      };
    case "duplicate_type":
      // Mirrors the ingest ResolveControl's "Merge / Keep separate": approving MERGES the pair;
      // leaving it unchecked keeps them separate. The reversible tag (meta) says it can be undone.
      return {
        summary: other
          ? `Merge the “${subject}” type into “${other}”.`
          : `Merge the “${subject}” type into its match.`,
        keeps: other
          ? `“${other}” stays — everything typed “${subject}” moves under it.`
          : undefined,
        changes: `“${subject}” becomes an alias of “${other || "its match"}”. You can split them back out.`,
      };
    default:
      return null;
  }
}

/** Human, jargon-free detail line for a report-only finding (no "(vector-similar)"/">365d" leaks). */
export function reportDetail(f: MaintenanceFinding): string {
  const subject = subjectOf(f);
  switch (f.kind) {
    case "empty_entity":
      return `“${subject}” — a name stoa hasn't learned any facts about yet.`;
    case "stale_claim":
      return `“${subject}” may be out of date or already replaced.`;
    case "dangling_link":
      return `A link points at “${subject}”, which isn't written yet.`;
    case "duplicate_relation": {
      const other = (f.related_label && f.related_label.trim()) || "";
      return other
        ? `The “${subject}” connection looks like “${other}”.`
        : `The “${subject}” connection looks like another one.`;
    }
    default:
      return f.detail || subject;
  }
}

/** Whether applying an approved set includes any PERMANENT (non-reversible) change — drives the
 *  confirm-step's honesty ("this can't be undone"). */
export function hasPermanentChange(approvedKinds: string[]): boolean {
  return approvedKinds.some((k) => metaFor(k).reversible === false);
}

/** The human reason label for a per-item prune outcome (server `reason` → sentence). */
export function outcomeReasonLabel(reason: string): string {
  switch (reason) {
    case "applied": return "Applied";
    case "not approved": return "Skipped — you didn't approve it";
    case "report-only": return "Review only — nothing to apply";
    case "no change needed": return "No change needed — already resolved";
    default: return reason;
  }
}
