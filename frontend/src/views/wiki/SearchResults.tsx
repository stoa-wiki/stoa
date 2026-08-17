import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { motion } from "motion/react";
import { ArrowRight, BookText, FileText, Loader2, Star } from "lucide-react";
import { searchLibrary } from "@/api/client";
import { typeColorVar } from "@/components/patterns/EntityType";
import { sourceRoute } from "@/lib/deeplink";
import type { LibraryHit } from "@/api/types";

/**
 * The Wiki's unified search results, type-delineated (Concepts · Source files · Pages) over
 * the real `GET /brains/:id/search`. Each hit is clickable to its home (a concept/page opens its
 * wiki page; a source opens its deep-link view) and carries a star toggle (favorites). Fail-open:
 * an errored search shows a gentle message, never a crash; an empty query is handled by the caller.
 */
const GROUP_ORDER = ["concept", "source", "page"] as const;
const GROUP_LABEL: Record<string, string> = { concept: "Concepts", source: "Source files", page: "Pages" };

export function SearchResults({
  brainId,
  query,
  onOpenPage,
  isFavorite,
  onToggleFavorite,
}: {
  brainId: string;
  query: string;
  onOpenPage: (path: string) => void;
  isFavorite: (type: string, ref: string) => boolean;
  onToggleFavorite: (type: string, ref: string) => void;
}) {
  const navigate = useNavigate();
  const { data, isLoading, isError } = useQuery({
    queryKey: ["library-search", brainId, query],
    queryFn: () => searchLibrary(brainId, query),
    enabled: !!brainId && query.trim().length > 0,
  });

  if (isLoading) {
    return (
      <div className="flex justify-center py-12">
        <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden />
      </div>
    );
  }
  if (isError) {
    return <p className="py-12 text-center text-sm text-destructive">Search hit a snag. Try again.</p>;
  }

  const results = data?.results ?? [];
  if (results.length === 0) {
    return (
      <p className="py-14 text-center text-sm text-muted-foreground">
        Nothing matches "{query}" yet.
      </p>
    );
  }

  const byType = (t: string) => results.filter((r) => r.type === t);

  const open = (hit: LibraryHit) => {
    if (hit.type === "source") navigate(sourceRoute(hit.brain_id, hit.ref));
    else onOpenPage(hit.ref); // page path OR concept — the caller routes to the Pages reader
  };

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
      {GROUP_ORDER.map((t) => {
        const hits = byType(t);
        if (hits.length === 0) return null;
        return (
          <div key={t} className="mb-6">
            <div className="key-label mb-2.5">{GROUP_LABEL[t]} · {hits.length}</div>
            <div className="flex flex-col gap-2">
              {hits.map((h) => (
                <ResultRow
                  key={`${h.type}:${h.ref}`}
                  hit={h}
                  starred={isFavorite(h.type, h.ref)}
                  onOpen={() => open(h)}
                  onToggle={() => onToggleFavorite(h.type, h.ref)}
                />
              ))}
            </div>
          </div>
        );
      })}
    </motion.div>
  );
}

function ResultRow({
  hit, starred, onOpen, onToggle,
}: {
  hit: LibraryHit;
  starred: boolean;
  onOpen: () => void;
  onToggle: () => void;
}) {
  return (
    <div className="edge-highlight flex items-center gap-3 rounded-[10px] border border-border bg-card px-3 py-2.5 transition-colors hover:border-primary/30">
      {hit.type === "concept" ? (
        <span className="size-2 shrink-0 rounded-full" style={{ background: typeColorVar(hit.subtitle) }} aria-hidden />
      ) : hit.type === "source" ? (
        <FileText className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      ) : (
        <BookText className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      )}
      <button onClick={onOpen} className="min-w-0 flex-1 text-left" aria-label={`Open ${hit.title}`}>
        <span className="block truncate text-[13.5px] font-medium">
          {hit.title}
          {hit.subtitle && <span className="font-normal text-muted-foreground"> · {hit.subtitle}</span>}
        </span>
      </button>
      <button
        onClick={onToggle}
        aria-label={starred ? `Unstar ${hit.title}` : `Star ${hit.title}`}
        aria-pressed={starred}
        className="shrink-0 text-muted-foreground transition-colors hover:text-primary"
      >
        <Star className="size-4" fill={starred ? "currentColor" : "none"} style={starred ? { color: "var(--primary)" } : undefined} aria-hidden />
      </button>
      <ArrowRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
    </div>
  );
}
