import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Sparkles, FileText, Layers, Link2, BookOpen, CornerUpLeft, Network, Loader2,
  AlertCircle, Star, Info, Clock,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { getConceptDetail, getPage } from "@/api/client";
import { EntityDot, typeLabel, typeColorVar } from "@/components/patterns/EntityType";
import { useFavorites } from "@/hooks/useFavorites";
import { sourceRoute } from "@/lib/deeplink";
import { formatValidInterval } from "@/lib/validtime";
import { cn } from "@/lib/utils";
import { CitationPeek } from "./CitationPeek";
import { HistoryStrip } from "./HistoryStrip";
import { HoverPeek } from "./HoverPeek";
import { WikiProse } from "./WikiProse";

/** "1 source" / "2 sources" — small pluralizer so the provenance + footer read naturally. */
function count(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Strip a trailing file extension for a calmer source label (Spec.pdf → Spec). */
function shortTitle(title: string): string {
  return title.replace(/\.(pdf|txt|md|eml|docx?|pptx?|csv|json)$/i, "");
}

/**
 * ConceptView: the reading pane of the Wiki workspace and the TRUST CORE of stoa's
 * auto-generated wiki. Every concept page shows, top to bottom:
 *
 *   1. type + alias chips
 *   2. the concept title (serif)
 *   3. a provenance line — "Built by stoa from <N> sources · <M> claims" (sources as pills)
 *   4. a structured-facts card: Type · Also-known-as · Key claims, each with an inline citation
 *      marker whose evidence peek shows the source title (+ passage when present) and opens the
 *      source; and Related concepts as chips that WRAP (never clip)
 *   5. the synthesized wiki prose (the entity page body, markdown)
 *   6. "Built from" — the source documents (clickable)
 *   7. a quiet metadata footer (linked-from · sources · related)
 *
 * Resiliency: the concept detail and the prose page load independently. A failed CONCEPT fetch
 * (e.g. a 404 deep-link) shows a calm "couldn't load this concept" with a way back — never a crash.
 * A failed PROSE fetch degrades gracefully: the facts card (the citations, the trust core) still
 * renders, with a soft note where the article would be. `passage` is nullable — the peek always
 * shows the source, and the passage only when the backend supplied it.
 */
export function ConceptView({ brainId, nodeId }: { brainId: string; nodeId: string }) {
  const navigate = useNavigate();

  const conceptQ = useQuery({
    queryKey: ["concept", brainId, nodeId],
    queryFn: () => getConceptDetail(brainId, nodeId),
    enabled: !!brainId && !!nodeId,
  });

  const concept = conceptQ.data;

  // The prose page loads only once we know its path; keyed by path so it caches per-page.
  const pagePath = concept?.page_path;
  const pageQ = useQuery({
    queryKey: ["page", brainId, pagePath],
    queryFn: () => getPage(brainId, pagePath!),
    enabled: !!brainId && !!pagePath,
  });

  const { favorites, toggle } = useFavorites(brainId);
  const isFav = favorites.some((f) => f.item_type === "concept" && f.item_ref === nodeId);

  // --- Loading + error states (the concept itself is the gate) -------------------------------
  if (conceptQ.isLoading) {
    return (
      <div
        data-testid="wiki-reading-pane"
        className="flex items-center justify-center py-24 text-muted-foreground"
      >
        <Loader2 className="size-6 animate-spin" aria-hidden />
      </div>
    );
  }

  if (conceptQ.isError || !concept) {
    return (
      <div
        data-testid="wiki-reading-pane"
        className="mx-auto max-w-md py-24 text-center"
      >
        <AlertCircle className="mx-auto size-8 text-muted-foreground" aria-hidden />
        <p className="mt-4 text-sm font-medium text-foreground">Couldn't load this concept.</p>
        <p className="mt-1 text-sm text-muted-foreground">
          It may have been removed, or a source is still being processed.
        </p>
        <div className="mt-5 flex items-center justify-center gap-3">
          <button
            type="button"
            onClick={() => conceptQ.refetch()}
            className="rounded-md border border-border bg-card px-3 py-1.5 text-sm text-foreground transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            Try again
          </button>
          <button
            type="button"
            onClick={() => navigate(`/brains/${brainId}?tab=wiki`)}
            className="text-sm text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            Back to Knowledge
          </button>
        </div>
      </div>
    );
  }

  const nSources = concept.built_from.length;
  const nClaims = concept.key_claims.length;
  const provSources = concept.built_from.slice(0, 3);

  return (
    <div data-testid="wiki-reading-pane" className="mx-auto max-w-[760px]">
      {/* 1 · type + alias chips (top), with a favorite star pushed to the right */}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span
          className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold"
          style={{
            color: typeColorVar(concept.type),
            // color-mix keeps the chip tinted on the type's own hue without inventing a token.
            background: `color-mix(in oklab, ${typeColorVar(concept.type)} 14%, transparent)`,
          }}
        >
          <EntityDot type={concept.type} />
          {typeLabel(concept.type)}
        </span>
        {concept.aliases.slice(0, 3).map((a) => (
          <span
            key={a}
            className="rounded-full border border-border bg-secondary px-2.5 py-0.5 text-[11.5px] text-muted-foreground"
          >
            {a}
          </span>
        ))}
        <button
          type="button"
          onClick={() => toggle.mutate({ itemType: "concept", itemRef: nodeId })}
          aria-label={isFav ? `Unstar ${concept.name}` : `Star ${concept.name}`}
          aria-pressed={isFav}
          className={cn(
            "ml-auto rounded-md p-1.5 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
            isFav ? "text-primary" : "text-muted-foreground hover:text-foreground",
          )}
        >
          <Star className={cn("size-[18px]", isFav && "fill-current")} aria-hidden />
        </button>
      </div>

      {/* 2 · title */}
      <h1 className="font-display text-[34px] leading-tight tracking-tight text-foreground">
        {concept.name}
      </h1>

      {/* 3 · provenance line */}
      <div
        data-testid="provenance-line"
        className="mb-6 mt-2 flex flex-wrap items-center gap-x-2 gap-y-1.5 text-[12.5px] text-muted-foreground"
      >
        <Sparkles className="size-3.5 shrink-0 text-accent" aria-hidden />
        <span>Built by stoa from</span>
        {provSources.map((s) => (
          <button
            key={s.source_id}
            type="button"
            onClick={() => navigate(sourceRoute(brainId, s.source_id))}
            className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-2.5 py-0.5 text-[11.5px] text-ink-soft transition-colors hover:border-accent hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            <FileText className="size-3 text-accent" aria-hidden />
            {shortTitle(s.title)}
          </button>
        ))}
        {nSources > 3 && <span className="text-ink-faint">+{nSources - 3} more</span>}
        <span className="opacity-50">·</span>
        <span>{count(nSources, "source")}</span>
        <span className="opacity-50">·</span>
        <span>{count(nClaims, "claim")}</span>
      </div>

      {/* 4 · structured facts card */}
      <div className="mb-7 rounded-[var(--radius)] border border-border bg-card p-5 shadow-sm">
        <div className="mb-4 flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-wider text-ink-faint">
          <Layers className="size-3 text-accent" aria-hidden />
          <span>Structured facts</span>
          <span className="font-normal normal-case tracking-normal text-muted-foreground">
            · extracted &amp; maintained by stoa · hover a citation to see the evidence
          </span>
        </div>

        <div className="grid gap-6 md:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
          {/* Type + aliases */}
          <div>
            <div className="text-[11px] font-bold uppercase tracking-wider text-ink-faint">Type</div>
            <div className="mt-2 inline-flex items-center gap-2 text-sm text-foreground">
              <EntityDot type={concept.type} />
              {typeLabel(concept.type)}
            </div>
            <div className="mt-4 text-[11px] font-bold uppercase tracking-wider text-ink-faint">
              Also known as
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              {concept.aliases.length ? (
                concept.aliases.map((a) => (
                  <span
                    key={a}
                    className="rounded-full border border-border bg-surface-2 px-2.5 py-0.5 text-[11.5px] text-ink-soft"
                  >
                    {a}
                  </span>
                ))
              ) : (
                <span className="text-[12.5px] text-muted-foreground">No known aliases.</span>
              )}
            </div>
          </div>

          {/* Key claims — each cited */}
          <div>
            <div className="text-[11px] font-bold uppercase tracking-wider text-ink-faint">
              Key claims{" "}
              <span className="font-medium normal-case tracking-normal text-muted-foreground">
                · each cited
              </span>
            </div>
            {nClaims ? (
              <ul className="mt-2.5 flex flex-col gap-2.5">
                {concept.key_claims.map((k) => {
                  // The claim's real-world validity interval, pre-formatted per its stated
                  // precision (null → nothing to show). Coexisting time-scoped claims each carry their
                  // own interval so the list reads as a clean history, not contradictions.
                  const interval = formatValidInterval(k.valid_from, k.valid_to, k.valid_precision);
                  return (
                  <li
                    key={k.id}
                    className="relative pl-4 text-[13.5px] leading-relaxed text-ink-soft before:absolute before:left-0 before:top-2 before:size-[5px] before:rounded-full before:bg-accent before:content-['']"
                  >
                    {k.text}
                    {k.source_id && <CitationPeek brainId={brainId} claim={k} />}
                    {/* A small, MUTED real-world-validity chip ("2018–2022" / "since 2019").
                        Neutral `secondary` tint (never a status color) so time-scoped facts read as a
                        calm history. The title is plain English — no field-name / "bitemporal" jargon. */}
                    {interval && (
                      <Badge
                        variant="secondary"
                        data-testid="valid-interval"
                        title="When this was true in the real world"
                        className="ml-1.5 h-[19px] translate-y-px gap-1 px-2 align-middle text-[10.5px] font-medium text-muted-foreground"
                      >
                        <Clock className="size-2.5 shrink-0" aria-hidden />
                        {interval}
                      </Badge>
                    )}
                    {/* A CALM, muted note when stoa couldn't locate the claim's exact
                        quote in its source (source_verified === false). Soft amber `warn` chip — a
                        gentle "read with care", never the red destructive error. Verified + legacy
                        claims (source_verified true) show nothing. */}
                    {k.source_verified === false && (
                      <Badge
                        variant="warn"
                        data-testid="unverified-flag"
                        title="stoa couldn't locate the exact quote for this claim in its source — read it with extra care."
                        className="ml-1.5 h-[19px] translate-y-px gap-1 px-2 align-middle text-[10.5px] font-medium"
                      >
                        <Info className="size-2.5 shrink-0" aria-hidden />
                        source not verified
                      </Badge>
                    )}
                  </li>
                  );
                })}
              </ul>
            ) : (
              <p className="mt-2.5 text-[12.5px] text-muted-foreground">
                No structured claims yet — add a source and stoa will extract them.
              </p>
            )}
          </div>
        </div>

        {/* Related concepts — chips that WRAP */}
        <div className="my-4 border-t border-border" />
        <div className="mb-2.5 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-ink-faint">
          <Link2 className="size-3 text-accent" aria-hidden />
          Related concepts
        </div>
        {concept.related.length ? (
          <div data-testid="related-chips" className="flex flex-wrap gap-2">
            {concept.related.map((r) => (
              // Hover a related chip → a peek of that concept (type + name + relation) without leaving
              // this page; the click still opens it. We only have the relation here (no summary/counts
              // in the `related` payload), so the peek shows what's available — never fetches.
              <HoverPeek key={r.id} concept={{ name: r.name, type: r.type, summary: r.relation }}>
                <button
                  type="button"
                  onClick={() => navigate(`/brains/${brainId}/wiki/concepts/${r.id}`)}
                  // Read as a LINK, not a passive label: terracotta `--primary`
                  // border/text (the app's link colour) + the name underlines on hover, so it's
                  // obviously clickable. The relation verb is now legible (`text-muted-foreground`,
                  // not the near-invisible `text-ink-faint`) and reads BEFORE the name, so the chip
                  // reads naturally from this concept's view — "uses AWS Bedrock", not "AWS Bedrock uses".
                  className="group inline-flex max-w-full items-center gap-1.5 rounded-full border border-primary/40 bg-primary-soft px-2.5 py-1 text-[12.5px] text-primary transition-colors hover:border-primary hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                >
                  <EntityDot type={r.type} />
                  {r.relation && (
                    <span className="text-[11px] italic text-muted-foreground">{r.relation}</span>
                  )}
                  <span className="truncate underline-offset-2 group-hover:underline">{r.name}</span>
                </button>
              </HoverPeek>
            ))}
          </div>
        ) : (
          <p data-testid="related-chips" className="flex flex-wrap text-[12.5px] text-muted-foreground">
            No related concepts yet.
          </p>
        )}
      </div>

      {/* 4b · inline History strip — collapsed by default, right under the facts card. Expands to a
          timeline of how these facts evolved (add/supersede), with per-person attribution on a
          shared brain. Renders nothing when there's no history. */}
      <HistoryStrip brainId={brainId} nodeId={nodeId} />

      {/* 5 · the synthesized wiki prose */}
      <section className="mb-7">
        <div className="mb-3.5 flex items-center gap-2 border-b border-border pb-3 text-[12.5px] text-muted-foreground">
          <BookOpen className="size-3.5 text-accent" aria-hidden />
          The wiki article — same concept, in prose. Cited; rewrites itself as you add sources.
        </div>
        {pageQ.isLoading ? (
          <div className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden /> Loading the article…
          </div>
        ) : pageQ.isError || !pageQ.data ? (
          // Prose failed — the facts card above is intact; degrade to the summary + a soft note.
          <div className="max-w-[680px]">
            {concept.summary && (
              <p className="text-[15px] leading-relaxed text-ink-soft">{concept.summary}</p>
            )}
            <p className="mt-3 text-[12.5px] text-muted-foreground">
              The full article couldn't be loaded right now — the facts above are current.
            </p>
          </div>
        ) : (
          <div className="max-w-[680px]">
            {/* Wikilink-aware prose: `[[slug]]`s in the synthesized article (e.g. the
                `## Relationships` section) resolve to this concept's OWN neighbors and become
                clickable concept links; unresolved slugs stay plain text. NOT the shared Markdown
                (which chat/review summaries use and must stay literal-safe). */}
            <WikiProse
              body={pageQ.data.body || concept.summary}
              brainId={brainId}
              neighbors={[...concept.related, ...concept.backlinks]}
            />
          </div>
        )}
      </section>

      {/* 6 · Built from */}
      <section className="mb-7">
        <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-ink-faint">
          <FileText className="size-3 text-accent" aria-hidden />
          Built from · {count(nSources, "source")}
        </div>
        <div data-testid="built-from" className="mt-2.5 flex flex-col gap-1.5">
          {nSources ? (
            concept.built_from.map((s) => (
              <button
                key={s.source_id}
                type="button"
                onClick={() => navigate(sourceRoute(brainId, s.source_id))}
                className="inline-flex items-center gap-2 rounded-[9px] border border-border bg-card px-3 py-2 text-left text-[13px] text-ink-soft transition-colors hover:border-accent hover:bg-surface-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
              >
                <FileText className="size-3.5 shrink-0 text-accent" aria-hidden />
                <span className="min-w-0 truncate">{s.title}</span>
              </button>
            ))
          ) : (
            <span className="text-[12.5px] text-muted-foreground">No sources yet.</span>
          )}
        </div>
      </section>

      {/* 7 · quiet metadata footer */}
      <div
        data-testid="meta-footer"
        className="mt-7 flex flex-wrap items-center gap-2 border-t border-border pt-3.5 text-[11.5px] text-ink-faint"
      >
        <CornerUpLeft className="size-3" aria-hidden /> {count(concept.backlinks.length, "linked from", "linked from")}
        <span className="opacity-50">·</span>
        <FileText className="size-3" aria-hidden /> {count(nSources, "source")}
        <span className="opacity-50">·</span>
        <Network className="size-3" aria-hidden /> {count(concept.related.length, "related", "related")}
      </div>
    </div>
  );
}
