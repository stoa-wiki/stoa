/**
 * Browser-download helpers. A single, generalized primitive (`downloadBlob`) hands the user a file
 * on THEIR device — the whole point of the Export flow (files land locally, never in a server folder
 * the user can't reach). Best-effort and fully guarded: a non-browser environment (jsdom in tests, or
 * a browser without `URL.createObjectURL`) degrades to a no-op rather than throwing, so callers can
 * still confirm success via their own toast.
 */

/** Trigger a browser download of `blob` as `filename`. */
export function downloadBlob(blob: Blob, filename: string): void {
  try {
    const url = URL.createObjectURL(blob)
    const a = document.createElement("a")
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  } catch {
    /* object-URL API unavailable (tests / non-browser) — no-op. */
  }
}

/** Download a JSON document as `filename` (pretty-printed). Thin wrapper over `downloadBlob`. */
export function downloadJson(
  filename: string,
  doc: unknown,
  type = "application/ld+json",
): void {
  downloadBlob(new Blob([JSON.stringify(doc, null, 2)], { type }), filename)
}
