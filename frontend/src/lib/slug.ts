/**
 * Slugify a concept/entity name the SAME way the backend does (stoa/ingest/pages.py:slugify), so the
 * frontend can navigate concept → its wiki page at `entities/<slug>.md` without a round-trip. Keep in
 * lockstep with the backend: lowercase, strip non [a-z0-9\s-], collapse whitespace/dashes to one dash.
 */
export function slugify(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9\s-]/g, "")
    .replace(/[\s-]+/g, "-")
    .replace(/^-+|-+$/g, "");
}
