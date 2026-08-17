import { useMemo } from "react";
import { useNavigate } from "react-router-dom";
import ReactMarkdown, { defaultUrlTransform } from "react-markdown";
import { conceptRoute } from "@/lib/deeplink";
import { slugify } from "@/lib/slug";
import type { RelatedNode } from "@/api/types";

/**
 * The concept's synthesized wiki prose, rendered wikilink-aware.
 *
 * The backend's entity page body carries a `## Relationships` section whose lines look like
 * `- uses [[crdt]]` — an Obsidian-style `[[slug]]` link where `slug` is ALREADY slugified the same
 * way `ingest/pages.py` slugifies (so `[[crdt]]` came from a neighbor named "CRDT"). The shared
 * `@/components/Markdown` renders those as LITERAL text (`[[crdt]]`), which is dead + ugly. This
 * component makes them clickable, scoped to ConceptView so the shared Markdown (chat answers +
 * review summaries) stays plain.
 *
 * Resolution needs NO new fetch: each `[[slug]]` is matched against the concept's OWN already-loaded
 * neighbors (`related` + `backlinks`) via `slugify(neighbor.name)` (slug-parity with the backend,
 * so `slugify("CRDT") === "crdt"`). Our concept route is keyed on the NODE ID, not the slug — so a
 * resolved link navigates to `conceptRoute(brainId, node.id)`.
 *
 * Two outcomes, never a dead link:
 *   • slug resolves to a neighbor id → a clickable, keyboard-accessible link (a real <a>) that does
 *     a client-side `navigate(conceptRoute(...))`, styled with the on-brand terracotta `text-primary`
 *     link treatment (not the near-invisible `--accent`);
 *   • slug does NOT resolve (not among related/backlinks) → PLAIN text (just the slug), no broken link.
 */

/** Build a `slug → node id` map from the concept's own neighbors. First writer wins so `related`
 *  (outgoing) is preferred over a `backlinks` duplicate, but both are searched. */
export function buildLinkResolver(
  neighbors: RelatedNode[],
): (slug: string) => string | null {
  const bySlug = new Map<string, string>();
  for (const n of neighbors) {
    const s = slugify(n.name);
    if (s && !bySlug.has(s)) bySlug.set(s, n.id);
  }
  return (slug: string) => bySlug.get(slugify(slug)) ?? null;
}

const WIKILINK_SCHEME = "stoa-wiki:";

/** Rewrite each `[[slug]]` → a markdown link whose href uses a sentinel scheme react-markdown will
 *  keep (via `urlTransform` below), so we can intercept just those anchors in the `a` renderer. The
 *  visible link text is the slug itself. */
function linkifyWikilinks(body: string): string {
  return body.replace(/\[\[([^\]]+)\]\]/g, (_m, slug) => {
    const s = String(slug).trim();
    return `[${s}](${WIKILINK_SCHEME}${encodeURIComponent(s)})`;
  });
}

export function WikiProse({
  body,
  brainId,
  neighbors,
}: {
  body: string;
  brainId: string;
  neighbors: RelatedNode[];
}) {
  const navigate = useNavigate();
  const resolve = useMemo(() => buildLinkResolver(neighbors), [neighbors]);
  const source = useMemo(() => linkifyWikilinks(body), [body]);

  return (
    <div className="stoa-markdown">
      <ReactMarkdown
        // Keep our sentinel scheme intact; everything else goes through react-markdown's default
        // (which sanitizes javascript:/data: etc.) so normal links stay safe.
        urlTransform={(url) =>
          url.startsWith(WIKILINK_SCHEME) ? url : defaultUrlTransform(url)
        }
        components={{
          a: ({ href, children, ...rest }) => {
            if (href?.startsWith(WIKILINK_SCHEME)) {
              const slug = decodeURIComponent(href.slice(WIKILINK_SCHEME.length));
              const id = resolve(slug);
              // Unresolved → plain text (just the slug), never a dead link.
              if (!id) return <>{children}</>;
              return (
                <a
                  href={conceptRoute(brainId, id)}
                  onClick={(e) => {
                    e.preventDefault();
                    navigate(conceptRoute(brainId, id));
                  }}
                  className="text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
                >
                  {children}
                </a>
              );
            }
            // A normal (non-wikilink) link in the prose — open safely in a new tab.
            return (
              <a href={href} target="_blank" rel="noreferrer" {...rest}>
                {children}
              </a>
            );
          },
        }}
      >
        {source}
      </ReactMarkdown>
    </div>
  );
}
