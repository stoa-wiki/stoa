import { cn } from "@/lib/utils";

/**
 * Entity-type vocabulary for the knowledge graph + Library. Each type reads from a
 * --chart-* token (org=terracotta, project=verdigris, person=ochre, concept=plum,
 * event=olive). `EntityDot` is the small colored node marker; `EntityTypeLabel` pairs it
 * with the type name.
 *
 * The backend `Node.type` is a FREE-FORM LLM string (e.g. "organization", "org", "service",
 * "technology", "location"). `typeColorVar()` maps it to a palette slot gracefully — known
 * synonyms map to their family; anything unknown gets a STABLE colour by hashing the string
 * across the 5 chart slots, so the gallery + graph stay legible without inventing tokens.
 */
export type EntityType = "organization" | "project" | "person" | "concept" | "event";

export const ENTITY_TYPE_VAR: Record<EntityType, string> = {
  organization: "var(--chart-1)",
  project: "var(--chart-2)",
  person: "var(--chart-3)",
  concept: "var(--chart-4)",
  event: "var(--chart-5)",
};

const LABEL: Record<EntityType, string> = {
  organization: "Organization",
  project: "Project",
  person: "Person",
  concept: "Concept",
  event: "Event",
};

// Synonyms the LLM commonly emits → a canonical family. Extend here (a token, not a magic value).
const SYNONYM: Record<string, EntityType> = {
  organization: "organization", org: "organization", company: "organization", team: "organization",
  project: "project", product: "project", service: "project", initiative: "project", system: "project",
  person: "person", people: "person", individual: "person", author: "person",
  concept: "concept", topic: "concept", idea: "concept", technology: "concept", tech: "concept",
  term: "concept", method: "concept", thing: "concept",
  event: "event", meeting: "event", milestone: "event", date: "event",
  place: "event", location: "event",
};

const CHART_VARS = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];

/** Resolve any backend type string → a canonical EntityType when we recognize it, else null. */
export function canonicalType(raw: string | undefined | null): EntityType | null {
  const key = (raw || "").trim().toLowerCase();
  return SYNONYM[key] ?? null;
}

/** A CSS colour var for any type string — a known family's --chart-*, else a stable hash slot. */
export function typeColorVar(raw: string | undefined | null): string {
  const canon = canonicalType(raw);
  if (canon) return ENTITY_TYPE_VAR[canon];
  const key = (raw || "").trim().toLowerCase();
  if (!key) return "var(--muted-foreground)";
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  return CHART_VARS[h % CHART_VARS.length];
}

/** A human label for any type string — Title-cased, using the canonical family name when known. */
export function typeLabel(raw: string | undefined | null): string {
  const canon = canonicalType(raw);
  if (canon) return LABEL[canon];
  const s = (raw || "").trim();
  if (!s) return "Concept";
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function EntityDot({ type, className }: { type: EntityType | string; className?: string }) {
  return (
    <span
      className={cn("inline-block size-2 shrink-0 rounded-full", className)}
      style={{ background: typeColorVar(type) }}
      aria-hidden
    />
  );
}

export function EntityTypeLabel({ type }: { type: EntityType | string }) {
  return (
    <span className="inline-flex items-center gap-2 text-sm text-foreground">
      <EntityDot type={type} />
      {typeLabel(type)}
    </span>
  );
}
