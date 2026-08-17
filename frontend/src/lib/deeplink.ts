/**
 * Turn a server-built `stoa_url` into an in-app SPA route when it's same-origin.
 *
 * The backend emits `https://<origin>/brains/{id}/sources/{sid}#passage-{n}` — an absolute URL so
 * external MCP clients (ChatGPT/Claude.ai/Cursor) can open it too. Inside the stoa web UI we prefer
 * a client-side navigation (keep SPA state, no full reload), so we extract the path+hash when the URL
 * points at our own origin. A cross-origin or malformed URL returns null → the caller falls back to a
 * plain link (or its known source_id). We NEVER trust the URL's host to route — only same-origin
 * links become in-app navigations; anything else is treated as external.
 */
export function stoaUrlToRoute(stoaUrl: string): string | null {
  if (!stoaUrl) return null;
  try {
    const u = new URL(stoaUrl, window.location.origin);
    if (u.origin !== window.location.origin) return null; // external → let the browser handle it
    return u.pathname + u.search + u.hash;
  } catch {
    return null;
  }
}

/** The in-app source route for a (brainId, sourceId[, passage]) — the fallback when a source has no
 *  usable `stoa_url` but we still know its ids (from the citation/source entry). */
export function sourceRoute(brainId: string, sourceId: string, passage?: number): string {
  const base = `/brains/${brainId}/sources/${sourceId}`;
  return passage != null ? `${base}#passage-${passage}` : base;
}

/** Parse the passage ordinal out of a `#passage-{n}` fragment — the exact fragment `sourceRoute`
 *  emits, and the target SourceView scrolls to on a citation deep-link. Returns the integer ordinal,
 *  or null for an absent / non-passage / malformed fragment (with or without a leading `#`). Kept
 *  here so the `#passage-{n}` convention has a SINGLE home alongside the code that produces it. */
export function passageOrdinalFromHash(hash: string | null | undefined): number | null {
  if (!hash) return null;
  const m = /^#?passage-(\d+)$/.exec(hash);
  return m ? Number(m[1]) : null;
}

/** The in-app route for a concept deep-link (the Wiki tab's Knowledge sub-tab, opened on a specific
 *  concept). A later task makes WikiView read the `:conceptId` param to open the concept detail;
 *  this route resolves to the brain workspace so the link never 404s. */
export function conceptRoute(brainId: string, conceptId: string): string {
  return `/brains/${brainId}/wiki/concepts/${conceptId}`;
}
