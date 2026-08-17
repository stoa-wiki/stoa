import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import {
  ArrowRight, BookOpen, Clock, LayoutGrid, Loader2, Network, PanelLeft, Pin, Search, Sparkles, Upload,
} from "lucide-react";
import { Input } from "@/components/ui/input";
import { listConcepts, listSources } from "@/api/client";
import { useFavorites } from "@/hooks/useFavorites";
import { useHostingEdition } from "@/hooks/useHostingEdition";
import { LocationBadge } from "@/components/patterns/LocationBadge";
import { typeColorVar, typeLabel } from "@/components/patterns/EntityType";
import { conceptRoute, sourceRoute } from "@/lib/deeplink";
import { cn } from "@/lib/utils";
import type { Concept, SourceSummary } from "@/api/types";
import { HoverPeek } from "./HoverPeek";
import { TreePane } from "./TreePane";

/**
 * The Wiki tab's Knowledge LANDING (the locked "Ask-hybrid" design). The chatbox is the hero;
 * everything below is calm, on-demand browse:
 *
 *   1. a centered ask/search bar — Enter routes into the brain's existing ask flow (Interact tab,
 *      `?ask=…`, the same seam Home's composer uses — no new search backend);
 *   2. a quiet provenance line — "Built by stoa from N sources · M concepts" (+ a location badge);
 *   3. Pinned — the caller's favorite concepts as cards, FALLING BACK to the most-connected concepts
 *      (by `degree`) when there are no favorites, so the shelf is never empty on a filled brain;
 *   4. Recently added — the newest sources (the API orders by ingested_at desc), each with its
 *      concept-count + who added it ("added by you" when solo/none-mode);
 *   5. a quiet "Browse all N concepts →" control that reveals the demoted typed-entity gallery
 *      (a facet bar All/Concepts/People/Organizations/Projects/Events + concept cards);
 *   6. an empty-brain onboarding CTA when the brain has 0 concepts AND 0 sources.
 *
 * Counts are DERIVED (the Brain type carries none): sources from `listSources().length`, concepts
 * from `ConceptsPage.total`. Resilient: each query renders its own gentle fallback, never a crash.
 */

const PINNED_COUNT = 4;
const RECENT_COUNT = 4;

// The demoted gallery's facet bar. "All" + the canonical entity families (label ⇄ backend synonym).
const FACETS: { label: string; type: string | null }[] = [
  { label: "All", type: null },
  { label: "Concepts", type: "concept" },
  { label: "People", type: "person" },
  { label: "Organizations", type: "organization" },
  { label: "Projects", type: "project" },
  { label: "Events", type: "event" },
];

export function KnowledgeLanding({ brainId }: { brainId: string }) {
  const navigate = useNavigate();
  const [browseAll, setBrowseAll] = useState(false);
  const [query, setQuery] = useState("");
  // The foldered TREE (the same rail used in the reading workspace) is available on the landing too,
  // but stays out of the way: COLLAPSED by default, revealed by a slim "Browse" toggle. On the
  // landing there's no open concept, so nothing auto-expands — the groups sit naturally collapsed.
  const [treeOpen, setTreeOpen] = useState(false);

  const sourcesQ = useQuery({
    queryKey: ["sources", brainId],
    queryFn: () => listSources(brainId),
    enabled: !!brainId,
  });
  const conceptsQ = useQuery({
    queryKey: ["concepts", brainId, null],
    queryFn: () => listConcepts(brainId, { limit: 500 }),
    enabled: !!brainId,
  });
  const { favorites } = useFavorites(brainId);

  const sources = sourcesQ.data ?? [];
  const concepts = conceptsQ.data?.concepts ?? [];
  const conceptTotal = conceptsQ.data?.total ?? 0;
  const sourceCount = sources.length;

  // The pinned shelf: the caller's favorite CONCEPTS resolved to full cards, else the most-connected
  // concepts as a sensible default so a filled brain always shows entry points.
  const favoriteRefs = useMemo(
    () => new Set(favorites.filter((f) => f.item_type === "concept").map((f) => f.item_ref)),
    [favorites],
  );
  const hasFavoriteConcepts = favoriteRefs.size > 0;
  const pinned = useMemo(() => {
    if (hasFavoriteConcepts) {
      // Cross-reference favorite refs (node ids) against the loaded concepts for a full card
      // (summary/type/degree). A favorite whose concept isn't in the page is dropped, not faked.
      return concepts.filter((c) => favoriteRefs.has(c.id)).slice(0, PINNED_COUNT);
    }
    return [...concepts].sort((a, b) => b.degree - a.degree).slice(0, PINNED_COUNT);
  }, [concepts, favoriteRefs, hasFavoriteConcepts]);

  const recent = sources.slice(0, RECENT_COUNT);

  // Ask flow: reuse the brain's existing ask seam (the Interact tab auto-runs `?ask=…`, exactly as
  // Home's composer does). We do NOT build a new search backend here.
  const submitAsk = () => {
    const q = query.trim();
    if (!q) return;
    navigate(`/brains/${brainId}?tab=interact&ask=${encodeURIComponent(q)}`);
  };

  const isLoading = sourcesQ.isLoading || conceptsQ.isLoading;
  const isEmpty = !isLoading && conceptTotal === 0 && sourceCount === 0;

  if (isLoading) {
    return (
      <div className="flex justify-center py-20" data-testid="wiki-knowledge">
        <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
      </div>
    );
  }

  if (isEmpty) {
    return (
      <div data-testid="wiki-knowledge">
        <EmptyBrain brainId={brainId} />
      </div>
    );
  }

  if (browseAll) {
    return (
      <div data-testid="wiki-knowledge">
        <BrowseAll brainId={brainId} total={conceptTotal} onBack={() => setBrowseAll(false)} />
      </div>
    );
  }

  return (
    <div data-testid="wiki-knowledge" className="flex gap-4">
      {/* The foldered tree rail — collapsed by default, a slim "Browse" toggle reveals/hides it. */}
      <TreeRail brainId={brainId} open={treeOpen} onToggle={() => setTreeOpen((v) => !v)} />

      <div className="min-w-0 flex-1">
      {/* 1 · the hero — a centered ask bar */}
      <div className="mx-auto flex max-w-[720px] flex-col items-center px-2 pb-2 pt-10 text-center">
        <div className="relative w-full">
          <Search className="absolute left-4 top-1/2 size-5 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                submitAsk();
              }
            }}
            placeholder="Ask a question, or find a concept…"
            aria-label="Ask a question, or find a concept"
            className="h-14 rounded-[16px] pl-12 pr-4 text-[16px] shadow-sm"
          />
        </div>

        {/* 2 · the one quiet provenance line */}
        <ProvenanceLine sourceCount={sourceCount} conceptTotal={conceptTotal} />
      </div>

      <div className="mx-auto max-w-[900px]">
        {/* 3 · Pinned / most-connected */}
        {pinned.length > 0 && (
          <section className="mt-8">
            <ShelfLabel
              icon={hasFavoriteConcepts ? <Pin className="size-3.5" aria-hidden /> : <Sparkles className="size-3.5" aria-hidden />}
              text={hasFavoriteConcepts ? "Pinned" : "Most connected"}
            />
            <div className="grid grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-3">
              {pinned.map((c) => (
                <EntryCard key={c.id} concept={c} onOpen={() => navigate(conceptRoute(brainId, c.id))} />
              ))}
            </div>
          </section>
        )}

        {/* 4 · Recently added — with who added it */}
        {recent.length > 0 && (
          <section className="mt-9">
            <ShelfLabel icon={<Clock className="size-3.5" aria-hidden />} text="Recently added" />
            <div className="flex flex-col gap-2">
              {recent.map((s) => (
                <RecentRow key={s.id} source={s} onOpen={() => navigate(sourceRoute(brainId, s.id))} />
              ))}
            </div>
          </section>
        )}

        {/* 5 · quiet reveal of the demoted typed gallery */}
        {conceptTotal > 0 && (
          <button
            type="button"
            onClick={() => setBrowseAll(true)}
            className="mt-9 inline-flex items-center gap-2 rounded-full border border-border bg-card px-4 py-2 text-[13px] text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground"
          >
            <LayoutGrid className="size-3.5" aria-hidden />
            Browse all {conceptTotal} concept{conceptTotal === 1 ? "" : "s"}
            <ArrowRight className="size-3.5" aria-hidden />
          </button>
        )}
      </div>
      </div>
    </div>
  );
}

/**
 * The landing's tree rail — the shipped `TreePane` behind a slim expand/collapse control. Collapsed
 * (default) it's just a narrow vertical "Browse" handle so it's discoverable but out of the way;
 * expanded it's the full foldered tree beside the landing content. No `conceptId` is passed (there's
 * no open concept on the landing), so nothing auto-expands — the tree opens with its groups collapsed.
 *
 * Mobile: HIDDEN below `lg`. On a phone an open 264px rail beside the `flex-1` content column
 * would squeeze the content to nothing at 360px, and this rail is only a secondary browse shortcut —
 * the ask bar + shelves + "Browse all" are the primary landing, and the full foldered tree is still
 * reachable in the reading workspace once a concept is open. So we drop it below `lg` (content takes
 * the full width) and keep it exactly as-is at `lg+` — desktop is unchanged.
 */
function TreeRail({ brainId, open, onToggle }: { brainId: string; open: boolean; onToggle: () => void }) {
  return (
    <div className={cn("hidden shrink-0 lg:block", open ? "w-[264px]" : "w-9")}>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        aria-label="Browse"
        title={open ? "Hide browse tree" : "Browse the brain"}
        className={cn(
          "flex items-center gap-1.5 rounded-[10px] border border-border bg-card text-[12.5px] font-medium text-muted-foreground shadow-sm transition-colors hover:border-primary/30 hover:text-foreground",
          open ? "mb-2 w-full justify-center px-3 py-1.5" : "h-9 w-9 justify-center",
        )}
      >
        <PanelLeft className="size-3.5" aria-hidden />
        {open && <span>Browse</span>}
      </button>
      {open && (
        <div className="h-[70vh] overflow-hidden rounded-[12px] border border-border">
          <TreePane brainId={brainId} />
        </div>
      )}
    </div>
  );
}

function ProvenanceLine({ sourceCount, conceptTotal }: { sourceCount: number; conceptTotal: number }) {
  const location = useHostingEdition();
  return (
    <div className="mt-4 flex flex-wrap items-center justify-center gap-2 text-[13px] text-muted-foreground">
      <Sparkles className="size-3.5 text-primary" aria-hidden />
      <span>
        Built by stoa from <b className="font-medium text-foreground">{sourceCount} source{sourceCount === 1 ? "" : "s"}</b>
        {" · "}
        <span className="text-foreground">{conceptTotal} concept{conceptTotal === 1 ? "" : "s"}</span>
      </span>
      <LocationBadge location={location} size="sm" />
    </div>
  );
}

function ShelfLabel({ icon, text }: { icon: React.ReactNode; text: string }) {
  return (
    <div className="key-label mb-3 flex items-center gap-1.5">
      {icon}
      {text}
    </div>
  );
}

/** A compact Start-Here-style concept card for the Pinned / most-connected shelf. */
function EntryCard({ concept, onOpen }: { concept: Concept; onOpen: () => void }) {
  const col = typeColorVar(concept.type);
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={`Open ${concept.name}`}
      className="edge-highlight flex min-h-[120px] flex-col gap-2 rounded-[var(--radius)] border border-border bg-card p-3.5 text-left shadow-sm transition-colors hover:border-primary/30"
    >
      <span
        className="inline-flex w-fit items-center rounded-full px-2 py-0.5 text-[11px] font-medium"
        style={{ background: `color-mix(in oklab, ${col} 16%, transparent)`, color: col }}
      >
        {typeLabel(concept.type)}
      </span>
      <div className="font-display text-[15.5px] leading-tight">{concept.name}</div>
      <p className="line-clamp-2 flex-1 text-[12px] leading-[1.5] text-muted-foreground">
        {concept.summary || <span className="italic">No summary yet.</span>}
      </p>
    </button>
  );
}

/** A recently-added source row: kind icon + title + concept-count · when · who added it. */
function RecentRow({ source, onOpen }: { source: SourceSummary; onOpen: () => void }) {
  const who = source.added_by?.name;
  return (
    // Hover a row → a source peek (category + snippet + concept/claim counts) from the loaded
    // SourceSummary — no fetch, no navigation. The click still opens the source reader.
    <HoverPeek
      source={{
        title: source.title,
        category: source.category,
        snippet: source.snippet,
        conceptCount: source.concept_count,
        claimCount: source.claim_count,
      }}
    >
      <button
        type="button"
        onClick={onOpen}
        aria-label={`Open ${source.title}`}
        className="edge-highlight flex items-center gap-3 rounded-[10px] border border-border bg-card px-3.5 py-2.5 text-left transition-colors hover:border-primary/30"
      >
        <BookOpen className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        <span className="min-w-0 flex-1 truncate text-[13.5px] font-medium">{source.title}</span>
        <span className="shrink-0 text-[12px] text-muted-foreground">
          {source.concept_count} concept{source.concept_count === 1 ? "" : "s"}
          {source.added_at ? ` · ${formatWhen(source.added_at)}` : ""}
        </span>
        <span className="shrink-0 text-[11.5px] text-muted-foreground">
          {who ? `added by ${who}` : "added by you"}
        </span>
      </button>
    </HoverPeek>
  );
}

/** The demoted "Browse all" destination: a facet bar + the typed concept gallery. */
function BrowseAll({
  brainId, total, onBack,
}: {
  brainId: string;
  total: number;
  onBack: () => void;
}) {
  const navigate = useNavigate();
  const [type, setType] = useState<string | null>(null);

  const { data, isLoading, isError } = useQuery({
    queryKey: ["concepts", brainId, type],
    queryFn: () => listConcepts(brainId, { type: type ?? undefined, limit: 500 }),
    enabled: !!brainId,
  });
  const concepts = data?.concepts ?? [];

  return (
    <div>
      <button
        type="button"
        onClick={onBack}
        className="mb-4 inline-flex items-center gap-1.5 text-[13px] text-muted-foreground transition-colors hover:text-foreground"
      >
        <ArrowRight className="size-3.5 rotate-180" aria-hidden />
        Back
      </button>

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="key-label flex items-center gap-1.5">
          <LayoutGrid className="size-3.5" aria-hidden /> All concepts
        </div>
        <div className="ml-auto flex flex-wrap gap-1.5">
          {FACETS.map((f) => (
            <button
              key={f.label}
              type="button"
              onClick={() => setType(f.type)}
              className={
                "inline-flex items-center rounded-full border px-3 py-1 text-[12.5px] font-medium transition-colors " +
                (type === f.type
                  ? "border-primary/40 bg-primary-soft text-foreground"
                  : "border-border bg-card text-muted-foreground hover:text-foreground")
              }
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {isLoading ? (
        <div className="flex justify-center py-16">
          <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
        </div>
      ) : isError ? (
        <p className="py-12 text-center text-sm text-destructive">Couldn't load concepts. Refresh to try again.</p>
      ) : concepts.length === 0 ? (
        <p className="py-10 text-center text-sm text-muted-foreground">
          {type ? "No entities of this type." : `No concepts yet — there are ${total} across this brain.`}
        </p>
      ) : (
        <motion.div
          initial="hidden"
          animate="show"
          variants={{ show: { transition: { staggerChildren: 0.03 } } }}
          // Mobile: a single column below `sm` so a 260px min-track can't overflow the
          // ~320px content width at 360px; the auto-fill gallery returns at `sm+` (desktop unchanged).
          className="grid grid-cols-1 gap-3.5 sm:grid-cols-[repeat(auto-fill,minmax(260px,1fr))]"
        >
          {concepts.map((c) => (
            <ConceptCard key={c.id} concept={c} onOpen={() => navigate(conceptRoute(brainId, c.id))} />
          ))}
        </motion.div>
      )}
    </div>
  );
}

/** A fuller concept card for the typed gallery (peek: type · title · summary · claims/links). */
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
      <span
        className="inline-flex w-fit items-center rounded-full px-2 py-0.5 text-[11px] font-medium"
        style={{ background: `color-mix(in oklab, ${col} 16%, transparent)`, color: col }}
      >
        {typeLabel(concept.type)}
      </span>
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

/** The empty-brain onboarding — "Your wiki writes itself" + a drop-a-doc CTA into the Ingest tab. */
function EmptyBrain({ brainId }: { brainId: string }) {
  const navigate = useNavigate();
  return (
    <div className="mx-auto max-w-[560px] px-4 py-16 text-center">
      <span className="mx-auto mb-4 flex size-14 items-center justify-center rounded-full bg-primary-soft">
        <Sparkles className="size-7 text-primary" aria-hidden />
      </span>
      <h1 className="font-display text-[26px]">Your wiki writes itself.</h1>
      <p className="mx-auto mt-3 max-w-[460px] text-[14px] leading-[1.6] text-muted-foreground">
        Drop in a document — a PDF, a meeting transcript, an email thread — and stoa reads it, then
        builds a <b className="font-medium text-foreground">knowledge graph</b>,{" "}
        <b className="font-medium text-foreground">cited wiki pages</b>, and a{" "}
        <b className="font-medium text-foreground">searchable map</b> from what's inside. You never
        file, tag, or link anything.
      </p>

      <div className="mx-auto mt-7 flex max-w-[440px] flex-col gap-3 text-left">
        <Step icon={<Upload className="size-4" aria-hidden />} title="1 · Drop a document" body="stoa extracts the people, concepts, and decisions." />
        <Step icon={<Network className="size-4" aria-hidden />} title="2 · It builds the graph" body="typed entities + relationships, connected automatically." />
        <Step icon={<BookOpen className="size-4" aria-hidden />} title="3 · Read & trust it" body="every claim is cited back to the source it came from." />
      </div>

      <button
        type="button"
        onClick={() => navigate(`/brains/${brainId}?tab=ingest`)}
        className="mt-7 inline-flex items-center gap-2 rounded-[12px] bg-primary px-5 py-2.5 text-[14px] font-medium text-primary-foreground shadow-sm transition-opacity hover:opacity-90"
      >
        <Upload className="size-4" aria-hidden />
        Drop in your first document
      </button>
    </div>
  );
}

function Step({ icon, title, body }: { icon: React.ReactNode; title: string; body: string }) {
  return (
    <div className="flex items-start gap-3 rounded-[10px] border border-border bg-card px-3.5 py-3">
      <span className="mt-0.5 text-primary">{icon}</span>
      <div>
        <div className="text-[13.5px] font-medium">{title}</div>
        <div className="text-[12.5px] text-muted-foreground">{body}</div>
      </div>
    </div>
  );
}

/** A calm relative "when" for a recently-added source (ISO timestamp → "today"/"3d ago"/date). */
function formatWhen(iso: string): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const days = Math.floor((Date.now() - then) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 7) return `${days}d ago`;
  if (days < 30) return `${Math.floor(days / 7)}w ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
