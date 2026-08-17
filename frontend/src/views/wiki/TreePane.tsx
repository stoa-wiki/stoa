import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, FileStack, FileText, Loader2, Network, Pin, Search, Star } from "lucide-react";
import { Input } from "@/components/ui/input";
import { listConcepts, listSources } from "@/api/client";
import { useFavorites } from "@/hooks/useFavorites";
import { canonicalType, typeColorVar, typeLabel } from "@/components/patterns/EntityType";
import { conceptRoute, sourceRoute } from "@/lib/deeplink";
import { cn } from "@/lib/utils";
import type { Concept, SourceSummary } from "@/api/types";
import { HoverPeek } from "./HoverPeek";

/**
 * The reading-workspace TREE: the quiet, auto-revealing left rail that orients you while
 * you read. It mirrors the mockup's `treePane()`/`autoExpand()` behavior (Obsidian file-explorer
 * auto-reveal), rebuilt on the app's tokens + components:
 *
 *   • a filter box on top (name/alias for concepts, title for sources) that narrows leaves live;
 *   • Pinned — the caller's favorite CONCEPTS (starred), so the shelf is a one-click return;
 *   • Concepts grouped by entity TYPE (canonical family order: Project · Concept · Person · Org ·
 *     Event, then any long-tail types), each group collapsible;
 *   • Sources grouped by CATEGORY (the backend's friendly genre label), each group collapsible;
 *   • AUTO-EXPAND to the open concept — the branch containing `conceptId` opens and its siblings
 *     collapse, so the tree reveals *where you are* without burying you in every branch. User
 *     toggles after that are preserved (we only auto-reveal once per opened concept).
 *
 * Leaf clicks navigate: a concept → the concept workspace (`conceptRoute`); a source → the standalone
 * source reader (`sourceRoute`, the existing source route — wiring the reader INTO the workspace is a
 * later task). Resilient: each query renders a gentle fallback, never a crash.
 */

// The canonical entity families, in the reading order the mockup groups them (CONCEPT_TYPE_ORDER).
// Unknown/long-tail types sort after these, alphabetically — legible without inventing tokens.
const TYPE_ORDER = ["project", "concept", "person", "organization", "event"];
// The friendly source-category order (mockup CATEGORY_ORDER); unknown categories sort after.
const CATEGORY_ORDER = ["Meetings", "Specs", "Design docs", "Research & Articles", "Email"];

/** The stable group key for a concept — its canonical family when we recognize the type, else the
 *  raw (lowercased) type. Two synonyms of one family share a group (e.g. "org"+"company" → org). */
function conceptGroupKey(type: string): string {
  return canonicalType(type) ?? ((type || "").trim().toLowerCase() || "concept");
}

export function TreePane({ brainId, conceptId }: { brainId: string; conceptId?: string }) {
  const navigate = useNavigate();
  const [filter, setFilter] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  // We auto-reveal a branch exactly once per opened concept (mockup's lastFocusKey guard) so that a
  // user who then expands/collapses groups by hand isn't overridden on every render.
  const autoAppliedFor = useRef<string | null>(null);

  const conceptsQ = useQuery({
    queryKey: ["concepts", brainId, null],
    queryFn: () => listConcepts(brainId, { limit: 500 }),
    enabled: !!brainId,
  });
  const sourcesQ = useQuery({
    queryKey: ["sources", brainId],
    queryFn: () => listSources(brainId),
    enabled: !!brainId,
  });
  const { favorites } = useFavorites(brainId);

  const concepts = conceptsQ.data?.concepts ?? [];
  const sources = sourcesQ.data ?? [];

  // The favorite-concept ids (favorites carry `item_type`/`item_ref`; a concept's ref is its node id).
  const favoriteRefs = useMemo(
    () => new Set(favorites.filter((f) => f.item_type === "concept").map((f) => f.item_ref)),
    [favorites],
  );

  const f = filter.trim().toLowerCase();
  const matchConcept = (c: Concept) =>
    !f || c.name.toLowerCase().includes(f) || c.aliases.some((a) => a.toLowerCase().includes(f));
  const matchSource = (s: SourceSummary) => !f || s.title.toLowerCase().includes(f);

  // Concepts grouped by type; groups ordered by the canonical family order, then long-tail A→Z.
  const conceptGroups = useMemo(() => {
    const by = new Map<string, Concept[]>();
    for (const c of concepts.filter(matchConcept)) {
      const key = conceptGroupKey(c.type);
      (by.get(key) ?? by.set(key, []).get(key)!).push(c);
    }
    return [...by.entries()].sort(([a], [b]) => {
      const ia = TYPE_ORDER.indexOf(a), ib = TYPE_ORDER.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [concepts, f]);

  // Sources grouped by friendly category; ordered by CATEGORY_ORDER, then long-tail A→Z.
  const sourceGroups = useMemo(() => {
    const by = new Map<string, SourceSummary[]>();
    for (const s of sources.filter(matchSource)) {
      const key = s.category || "Other";
      (by.get(key) ?? by.set(key, []).get(key)!).push(s);
    }
    return [...by.entries()].sort(([a], [b]) => {
      const ia = CATEGORY_ORDER.indexOf(a), ib = CATEGORY_ORDER.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sources, f]);

  const favoriteConcepts = useMemo(
    () => concepts.filter((c) => favoriteRefs.has(c.id) && matchConcept(c)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [concepts, favoriteRefs, f],
  );

  // The group holding the open concept — the branch autoExpand reveals.
  const activeConcept = conceptId ? concepts.find((c) => c.id === conceptId) : undefined;
  const activeGroupKey = activeConcept ? `type:${conceptGroupKey(activeConcept.type)}` : null;

  // All collapsible group keys (concept type groups + source category groups), for sibling-collapse.
  const allGroupKeys = useMemo(
    () => [
      ...conceptGroups.map(([k]) => `type:${k}`),
      ...sourceGroups.map(([k]) => `cat:${k}`),
    ],
    [conceptGroups, sourceGroups],
  );

  // AUTO-REVEAL: once per opened concept, collapse every group except the active branch. Runs when
  // the concept resolves against the loaded groups (not before), and never re-fires for the same
  // concept — so manual expand/collapse after that sticks.
  useEffect(() => {
    if (!conceptId || !activeGroupKey || allGroupKeys.length === 0) return;
    if (autoAppliedFor.current === conceptId) return;
    autoAppliedFor.current = conceptId;
    setCollapsed(new Set(allGroupKeys.filter((k) => k !== activeGroupKey)));
  }, [conceptId, activeGroupKey, allGroupKeys]);

  const toggleGroup = (key: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  // While filtering, every matching group is shown open (mockup: closed = !filterActive && …).
  const isOpen = (key: string) => !!f || !collapsed.has(key);

  const isLoading = conceptsQ.isLoading || sourcesQ.isLoading;

  return (
    <div data-testid="wiki-tree" className="flex h-full min-h-0 flex-col border-r border-border bg-secondary/40">
      <div className="p-3.5 pb-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter this brain…"
            aria-label="Filter this brain"
            className="h-9 rounded-[9px] bg-card pl-8 text-[13px]"
          />
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-8">
        {isLoading ? (
          <div className="flex justify-center py-8">
            <Loader2 className="size-4 animate-spin text-muted-foreground" aria-hidden />
          </div>
        ) : (
          <>
            {/* Pinned — favorite concepts, a one-click return. */}
            {favoriteConcepts.length > 0 && (
              <TreeSection icon={<Pin className="size-3" aria-hidden />} label="Pinned" count={favoriteConcepts.length}>
                {favoriteConcepts.map((c) => (
                  <ConceptLeaf
                    key={`fav-${c.id}`}
                    concept={c}
                    pinned
                    active={c.id === conceptId}
                    onOpen={() => navigate(conceptRoute(brainId, c.id))}
                  />
                ))}
              </TreeSection>
            )}

            {/* Concepts grouped by type. */}
            <TreeSection icon={<Network className="size-3" aria-hidden />} label="Concepts" count={concepts.length}>
              {conceptGroups.length === 0 ? (
                <p className="px-3 py-2 text-[12px] text-muted-foreground">No concepts match.</p>
              ) : (
                conceptGroups.map(([key, items]) => {
                  const groupKey = `type:${key}`;
                  return (
                    <TreeGroup
                      key={groupKey}
                      name={typeLabel(key)}
                      dotColor={typeColorVar(key)}
                      count={items.length}
                      open={isOpen(groupKey)}
                      onToggle={() => toggleGroup(groupKey)}
                    >
                      {items.map((c) => (
                        <ConceptLeaf
                          key={c.id}
                          concept={c}
                          active={c.id === conceptId}
                          onOpen={() => navigate(conceptRoute(brainId, c.id))}
                        />
                      ))}
                    </TreeGroup>
                  );
                })
              )}
            </TreeSection>

            {/* Sources grouped by friendly category. */}
            <TreeSection icon={<FileStack className="size-3" aria-hidden />} label="Sources" count={sources.length}>
              {sourceGroups.length === 0 ? (
                <p className="px-3 py-2 text-[12px] text-muted-foreground">No sources match.</p>
              ) : (
                sourceGroups.map(([key, items]) => {
                  const groupKey = `cat:${key}`;
                  return (
                    <TreeGroup
                      key={groupKey}
                      name={key}
                      dotColor="var(--muted-foreground)"
                      count={items.length}
                      open={isOpen(groupKey)}
                      onToggle={() => toggleGroup(groupKey)}
                    >
                      {items.map((s) => (
                        <SourceLeaf key={s.id} source={s} onOpen={() => navigate(sourceRoute(brainId, s.id))} />
                      ))}
                    </TreeGroup>
                  );
                })
              )}
            </TreeSection>
          </>
        )}
      </div>
    </div>
  );
}

function TreeSection({
  icon, label, count, children,
}: {
  icon: React.ReactNode; label: string; count: number; children: React.ReactNode;
}) {
  return (
    <div className="mt-4 first:mt-2">
      <div className="key-label flex items-center gap-1.5 px-3 pb-1.5">
        {icon}
        <span>{label}</span>
        <span className="ml-auto font-normal normal-case tracking-normal opacity-80">{count}</span>
      </div>
      {children}
    </div>
  );
}

function TreeGroup({
  name, dotColor, count, open, onToggle, children,
}: {
  name: string; dotColor: string; count: number; open: boolean; onToggle: () => void; children: React.ReactNode;
}) {
  return (
    <div className="my-px">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        // Mobile: min-h-11 (44px) meets the touch-target minimum for tapping a group open/shut;
        // `lg:min-h-0` drops back to the compact desktop density (unchanged there).
        className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[12.5px] font-semibold text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground lg:min-h-0"
      >
        <ChevronDown className={cn("size-3.5 shrink-0 text-muted-foreground/70 transition-transform", !open && "-rotate-90")} aria-hidden />
        <span className="size-[7px] shrink-0 rounded-full" style={{ background: dotColor }} aria-hidden />
        <span className="min-w-0 flex-1 truncate">{name}</span>
        <span className="text-[11px] font-normal text-muted-foreground/70">{count}</span>
      </button>
      {open && <div className="mt-px">{children}</div>}
    </div>
  );
}

function ConceptLeaf({
  concept, active, pinned, onOpen,
}: {
  concept: Concept; active: boolean; pinned?: boolean; onOpen: () => void;
}) {
  return (
    // Hover a concept leaf → a peek of it (type + summary + counts), straight from the loaded list —
    // no fetch, no navigation. The click still opens the concept. `degree` is the connection count
    // (how many other concepts it links to), so it maps to the peek's "links".
    <HoverPeek
      concept={{
        name: concept.name,
        type: concept.type,
        summary: concept.summary,
        claimCount: concept.claim_count,
        linkCount: concept.degree,
      }}
    >
      <button
        type="button"
        onClick={onOpen}
        aria-current={active ? "page" : undefined}
        className={cn(
          // Mobile: min-h-11 (44px) tap target for a leaf; `lg:min-h-0` keeps compact desktop density.
          "relative flex min-h-11 w-full items-center gap-2.5 rounded-lg py-1.5 pl-8 pr-2.5 text-left text-[12.5px] transition-colors lg:min-h-0",
          active
            ? "bg-secondary font-semibold text-foreground before:absolute before:bottom-1.5 before:left-4 before:top-1.5 before:w-[2.5px] before:rounded-full before:bg-primary before:content-['']"
            : "text-muted-foreground hover:bg-secondary hover:text-foreground",
        )}
      >
        {pinned ? (
          <Star className="size-3 shrink-0 fill-primary text-primary" aria-hidden />
        ) : (
          <span className="size-1.5 shrink-0 rounded-full" style={{ background: typeColorVar(concept.type) }} aria-hidden />
        )}
        <span className="min-w-0 flex-1 truncate">{concept.name}</span>
      </button>
    </HoverPeek>
  );
}

function SourceLeaf({ source, onOpen }: { source: SourceSummary; onOpen: () => void }) {
  return (
    <button
      type="button"
      onClick={onOpen}
      // Mobile: min-h-11 (44px) tap target; `lg:min-h-0` keeps compact desktop density.
      className="flex min-h-11 w-full items-center gap-2.5 rounded-lg py-1.5 pl-8 pr-2.5 text-left text-[12.5px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground lg:min-h-0"
    >
      <FileText className="size-3 shrink-0 text-muted-foreground/70" aria-hidden />
      <span className="min-w-0 flex-1 truncate">{source.title}</span>
    </button>
  );
}
