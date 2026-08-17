import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Home } from "lucide-react";
import { listConcepts } from "@/api/client";
import { canonicalType, typeLabel } from "@/components/patterns/EntityType";
import { cn } from "@/lib/utils";

/**
 * The TRIMMED reading-workspace breadcrumb. For an open concept it is exactly three crumbs
 * (the mockup's `centerPane()` crumb array, deliberately trimmed to avoid two crumbs pointing at the
 * same place):
 *
 *     Wiki  ›  <Type>  ›  <Title>
 *
 *   • "Wiki" → the Knowledge landing (clears the open concept — `?tab=wiki`, no `conceptId`);
 *   • "<Type>" → the landing's browse gallery filtered to that entity type (`?tab=wiki&browse=<type>`)
 *     — a MEANINGFUL destination, not a no-op, and NOT the same URL as "Wiki";
 *   • "<Title>" → the current page (non-clickable).
 *
 * There is NO redundant "Concepts" crumb (the type crumb already scopes into concepts). The concept's
 * name + type come from the cached concept list; while it loads we degrade to just the "Wiki" crumb.
 */
export function Breadcrumbs({ brainId, conceptId }: { brainId: string; conceptId?: string }) {
  const navigate = useNavigate();

  const { data } = useQuery({
    queryKey: ["concepts", brainId, null],
    queryFn: () => listConcepts(brainId, { limit: 500 }),
    enabled: !!brainId,
  });
  const concept = conceptId ? data?.concepts.find((c) => c.id === conceptId) : undefined;

  const goLanding = () => navigate(`/brains/${brainId}?tab=wiki`);
  // The browse token is the canonical family when we recognize the type (so the gallery facet
  // matches), else the raw lowercased type — either way a real, filtered destination.
  const browseToken = concept ? (canonicalType(concept.type) ?? concept.type.trim().toLowerCase()) : "";
  const goType = () => navigate(`/brains/${brainId}?tab=wiki&browse=${encodeURIComponent(browseToken)}`);

  return (
    <nav aria-label="Breadcrumb" className="flex min-w-0 flex-wrap items-center gap-0.5">
      <Crumb onClick={goLanding} icon={<Home className="size-3.5" aria-hidden />}>
        Wiki
      </Crumb>
      {concept && (
        <>
          <Sep />
          <Crumb onClick={goType}>{typeLabel(concept.type)}</Crumb>
          <Sep />
          <Crumb current>{concept.name}</Crumb>
        </>
      )}
    </nav>
  );
}

function Sep() {
  return <ChevronRight className="size-3.5 shrink-0 text-muted-foreground/50" aria-hidden />;
}

function Crumb({
  children, onClick, icon, current,
}: {
  children: React.ReactNode; onClick?: () => void; icon?: React.ReactNode; current?: boolean;
}) {
  if (current) {
    return (
      <span
        aria-current="page"
        className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-1 text-[12.5px] font-semibold text-foreground"
      >
        {icon}
        {children}
      </span>
    );
  }
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-1 text-[12.5px] font-medium text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground",
      )}
    >
      {icon}
      {children}
    </button>
  );
}
