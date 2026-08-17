import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import { ArrowRight, Filter, Loader2, Search } from "lucide-react";
import { Input } from "@/components/ui/input";
import { listConcepts } from "@/api/client";
import { typeColorVar, typeLabel } from "@/components/patterns/EntityType";
import { slugify } from "@/lib/slug";
import type { Concept } from "@/api/types";

/**
 * The Concepts gallery. Browse every concept/entity the brain extracted, as typed cards using
 * the --chart-* palette (dot + chip colored by `typeColorVar`, tolerant of the LLM's free-form type
 * strings). Type filter chips are driven by the brain's real distinct type set (from the endpoint).
 * Clicking a card opens its wiki page (`entities/<slug>.md`) — reusing the existing Pages reader,
 * (no separate concept-detail endpoint). Fills the Wiki "Concepts" view.
 */
export function ConceptsView({ brainId, onOpenConcept }: { brainId: string; onOpenConcept: (path: string) => void }) {
  const [type, setType] = useState<string | null>(null);
  const [q, setQ] = useState("");

  const { data, isLoading, isError } = useQuery({
    queryKey: ["concepts", brainId, type],
    queryFn: () => listConcepts(brainId, { type: type ?? undefined, limit: 500 }),
    enabled: !!brainId,
  });

  const concepts = data?.concepts ?? [];
  const types = data?.types ?? [];
  const filtered = q.trim()
    ? concepts.filter((c) => c.name.toLowerCase().includes(q.trim().toLowerCase()))
    : concepts;

  if (isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
      </div>
    );
  }
  if (isError) {
    return (
      <div className="rounded-[var(--radius)] border border-destructive/40 bg-destructive-soft p-6 text-center">
        <p className="text-sm text-destructive">Couldn't load concepts. Refresh to try again.</p>
      </div>
    );
  }
  if (concepts.length === 0 && !type) {
    return (
      <div className="rounded-[var(--radius)] border border-dashed border-border bg-card/50 p-12 text-center">
        <p className="text-sm text-muted-foreground">
          No concepts yet. Ingest a document and stoa extracts the people, orgs, projects and ideas it
          finds.
        </p>
      </div>
    );
  }

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2">
          <Filter className="size-4 text-muted-foreground" aria-hidden />
          <div className="flex flex-wrap gap-1.5">
            <TypeChip label="All" active={type === null} onClick={() => setType(null)} />
            {types.map((t) => (
              <TypeChip key={t} label={typeLabel(t)} color={typeColorVar(t)} active={type === t} onClick={() => setType(t)} />
            ))}
          </div>
        </div>
        <div className="relative ml-auto">
          <Search className="absolute left-2.5 top-2.5 size-3.5 text-muted-foreground" aria-hidden />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search concepts…"
            className="h-9 w-[220px] pl-8 text-[13px]"
          />
        </div>
      </div>

      {filtered.length === 0 ? (
        <p className="py-10 text-center text-sm text-muted-foreground">No concepts match your filter.</p>
      ) : (
        <motion.div
          initial="hidden"
          animate="show"
          variants={{ show: { transition: { staggerChildren: 0.03 } } }}
          className="grid grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-3.5"
        >
          {filtered.map((c) => (
            <ConceptCard key={c.id} concept={c} onOpen={() => onOpenConcept(`entities/${slugify(c.name)}.md`)} />
          ))}
        </motion.div>
      )}
    </div>
  );
}

function TypeChip({ label, color, active, onClick }: { label: string; color?: string; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={
        "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12.5px] font-medium transition-colors " +
        (active ? "border-primary/40 bg-primary-soft text-foreground" : "border-border bg-card text-muted-foreground hover:text-foreground")
      }
    >
      {color && <span className="size-2 rounded-full" style={{ background: color }} aria-hidden />}
      {label}
    </button>
  );
}

function ConceptCard({ concept, onOpen }: { concept: Concept; onOpen: () => void }) {
  const col = typeColorVar(concept.type);
  return (
    <motion.button
      variants={{ hidden: { opacity: 0, y: 10 }, show: { opacity: 1, y: 0 } }}
      whileHover={{ y: -3 }}
      onClick={onOpen}
      aria-label={`Open ${concept.name}`}
      className="edge-highlight flex min-h-[150px] flex-col gap-2 rounded-[var(--radius)] border border-border bg-card p-4 text-left shadow-sm transition-colors hover:border-primary/30"
    >
      <div className="flex items-center justify-between">
        <span
          className="inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium"
          style={{ background: `color-mix(in oklab, ${col} 16%, transparent)`, color: col }}
        >
          {typeLabel(concept.type)}
        </span>
      </div>
      <div className="font-display text-[17px]">{concept.name}</div>
      <p className="flex-1 text-[12.5px] leading-[1.5] text-muted-foreground">
        {concept.summary ? concept.summary.slice(0, 120) : <span className="italic">No summary yet.</span>}
      </p>
      <div className="mt-1 border-t border-border pt-2" />
      <div className="flex items-center justify-between text-[12px]">
        <span className="text-muted-foreground">
          {concept.claim_count} claim{concept.claim_count === 1 ? "" : "s"} · {concept.degree} link{concept.degree === 1 ? "" : "s"}
        </span>
        <span className="flex items-center gap-1 font-medium text-primary">
          Open <ArrowRight className="size-3.5" aria-hidden />
        </span>
      </div>
    </motion.button>
  );
}
