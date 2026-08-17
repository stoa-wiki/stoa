import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import { ArrowLeft, Download, FileCode, FileText, Loader2, Wand2 } from "lucide-react";
import { Markdown } from "@/components/Markdown";
import { ViewSwitcher } from "@/components/patterns/ViewSwitcher";
import { Button } from "@/components/ui/button";
import { getSourceContent, getSourceDetail, sourceRawUrl } from "@/api/client";
import { passageOrdinalFromHash } from "@/lib/deeplink";
import type { SourcePassage } from "@/api/types";

/**
 * The source reader — reached both from the in-app Sources browser AND from an external MCP client
 * following a `stoa_url` deep-link. Shows the source's header/metadata (from getSourceDetail)
 * plus a Denoised / Raw segmented toggle over its readable body:
 *
 *   • Denoised (default) — the cleaned markdown/text stoa extracted (the same text the graph is built
 *     from). The backend degrades gracefully: denoised_md → converted_md → passages → description.
 *   • Raw — the untouched original. A binary original (a PDF/image) returns an honest `note` instead
 *     of bytes; we surface that, never a garbled dump.
 *
 * Each variant's body comes from getSourceContent (cached per variant), rendered by its `format`
 * (markdown → <Markdown>, text → <pre>). We surface `note` (fallback/degraded), `is_binary`, and
 * `truncated` states so nothing fails silently. Visibility-scoped server-side (a source in a brain
 * you can't see is a clean 404 → the graceful error state).
 */

type Variant = "denoised" | "raw";

export function SourceView() {
  const { id: brainId, sourceId } = useParams<{ id: string; sourceId: string }>();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [variant, setVariant] = useState<Variant>("denoised");

  // "Back to brain". A source opened FROM a chat carries `?from=<conversationId>`; when
  // present we return to the Interact tab of that brain with `?c=<from>` so InteractTab restores the
  // conversation + its transcript (instead of remounting a fresh empty chat, the reported bug).
  // Absent `from` (a source reached from the Sources browser, or an older link) → today's plain
  // `/brains/{id}`. No brain at all (shouldn't happen) → home.
  const from = searchParams.get("from");
  const backToBrain = () => {
    if (!brainId) return navigate("/");
    navigate(from ? `/brains/${brainId}?tab=interact&c=${encodeURIComponent(from)}` : `/brains/${brainId}`);
  };

  const { data: source, isLoading, isError } = useQuery({
    queryKey: ["source", brainId, sourceId],
    queryFn: () => getSourceDetail(brainId!, sourceId!),
    enabled: !!brainId && !!sourceId,
  });

  return (
    <div className="mx-auto max-w-[760px] px-6 pb-20 pt-6">
      <button
        onClick={backToBrain}
        className="mb-5 inline-flex items-center gap-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground"
      >
        <ArrowLeft className="size-4" aria-hidden /> Back to the brain
      </button>

      {isLoading ? (
        <div className="flex justify-center py-16">
          <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
        </div>
      ) : isError || !source ? (
        <div className="rounded-[var(--radius)] border border-destructive/40 bg-destructive-soft p-6 text-center">
          <p className="text-sm text-destructive">Couldn't open this source. It may have been removed.</p>
        </div>
      ) : (
        <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.18 }}>
          <div className="mb-1 flex items-center gap-2.5">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-secondary-brand-soft px-2.5 py-0.5 text-xs font-medium text-secondary-brand">
              <FileText className="size-3" aria-hidden /> source
            </span>
            {source.content_type && (
              <span className="text-xs text-muted-foreground">{source.content_type}</span>
            )}
          </div>
          <h1 className="font-display text-[30px] tracking-[-0.02em]">{source.title}</h1>
          {source.description && (
            <p className="mt-1.5 text-[14.5px] text-ink-soft">{source.description}</p>
          )}

          {/* The Denoised / Raw toggle — the new primary. Reuses the shared segmented control. */}
          <div className="mt-5">
            <ViewSwitcher<Variant>
              value={variant}
              onChange={setVariant}
              layoutId="source-reader-variant"
              options={[
                { value: "denoised", label: <><Wand2 className="size-3.5" aria-hidden /> Denoised</> },
                { value: "raw", label: <><FileCode className="size-3.5" aria-hidden /> Raw original</> },
              ]}
            />
          </div>

          <SourceBody brainId={brainId!} sourceId={sourceId!} variant={variant} passages={source.passages} />
        </motion.div>
      )}
    </div>
  );
}

/** The variant body — fetched per (source, variant) from the content endpoint and rendered by its
 *  `format`. Surfaces the endpoint's graceful states (note / is_binary / truncated) and an inline,
 *  actionable error if the fetch fails — never a crash, never raw bytes for a binary original.
 *
 *  Deep-link (#passage-{n}): in the Denoised variant, when the source carries ordinal-keyed passages
 *  they're rendered as individual `id="passage-{ordinal}"` anchors (the target a citation deep-links
 *  to), and on landing (and on later hash changes) the targeted passage is scrolled into view and
 *  briefly highlighted. When there are no passages the reader falls back to the content endpoint's
 *  body (its graceful degradation/notes). Raw is always the untouched original body. */
function SourceBody({
  brainId, sourceId, variant, passages,
}: {
  brainId: string;
  sourceId: string;
  variant: Variant;
  passages: SourcePassage[];
}) {
  const location = useLocation();
  const [highlighted, setHighlighted] = useState<number | null>(null);
  const flashTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (flashTimer.current) clearTimeout(flashTimer.current); }, []);

  const { data, isLoading, isError } = useQuery({
    queryKey: ["source-content", brainId, sourceId, variant],
    queryFn: () => getSourceContent(brainId, sourceId, variant),
    enabled: !!brainId && !!sourceId,
  });

  // The Denoised variant renders each passage as its own `#passage-{ordinal}` anchor (deep-link
  // target). Raw / no-passages fall back to the content endpoint's single body below.
  const showPassages = variant === "denoised" && passages.length > 0;

  // Scroll to — and briefly highlight — the passage a `#passage-{n}` deep-link points at. Runs on
  // mount (via the router location hash) and on any later hash change; every DOM call is guarded so
  // it degrades to a no-op (jsdom, or a hash for a passage that doesn't exist) rather than throwing.
  useEffect(() => {
    if (!showPassages) return;
    const scrollToHash = (rawHash: string) => {
      const ordinal = passageOrdinalFromHash(rawHash);
      if (ordinal == null) return;                                  // no / non-passage hash → no-op
      const el = document.getElementById(`passage-${ordinal}`);
      if (!el) return;                                              // out of range → graceful no-op
      const prefersReduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
      el.scrollIntoView?.({ behavior: prefersReduced ? "auto" : "smooth", block: "center" });
      setHighlighted(ordinal);
      if (flashTimer.current) clearTimeout(flashTimer.current);
      flashTimer.current = setTimeout(() => { setHighlighted(null); flashTimer.current = null; }, 1600);
    };
    scrollToHash(location.hash);                                    // mount + in-app (router) nav
    const onHashChange = () => scrollToHash(window.location.hash);  // a direct browser hash edit
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [location.hash, passages, showPassages]);

  const note = data?.note;
  // When the body itself IS the note (a binary original or an empty variant), the centered message
  // below already carries it — don't repeat the note in the footnote. Otherwise the footnote shows
  // the endpoint's degradation/truncation note if present, else the calm default per variant.
  const bodyIsNote = !!data && (data.is_binary || !data.text);

  return (
    <>
      <div className="mt-4 rounded-[var(--radius-xl)] border border-border bg-card px-6 py-5 shadow-sm edge-highlight">
        {showPassages ? (
          // Ordinal-anchored passages — the deep-link targets. Rendered as prose (Markdown) so the
          // reader still reads naturally; each carries `id="passage-{ordinal}"` for #passage-{n}.
          <div className="space-y-5">
            {passages.map((p) => (
              <div
                key={p.ordinal}
                id={`passage-${p.ordinal}`}
                data-passage={p.ordinal}
                data-highlighted={highlighted === p.ordinal ? "true" : undefined}
                className={
                  "scroll-mt-24 rounded-[var(--radius)] px-3 py-2 transition-colors duration-700 " +
                  (highlighted === p.ordinal ? "bg-warn-soft" : "")
                }
              >
                <div className="text-[14.5px] leading-[1.65] text-ink-soft">
                  <Markdown>{p.text}</Markdown>
                </div>
              </div>
            ))}
          </div>
        ) : isLoading ? (
          <div className="flex justify-center py-10">
            <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden />
          </div>
        ) : isError || !data ? (
          <p className="py-6 text-center text-sm text-destructive">
            Couldn't load this view. Try again, or switch to the other tab.
          </p>
        ) : data.is_binary ? (
          // A binary original (PDF/image) — show the honest note, never the bytes. But it's not a
          // dead end: offer a direct download of the untouched original (the /raw route serves it as
          // an attachment, so this plain link triggers a download rather than an inline render).
          <div className="flex flex-col items-center gap-3 py-6 text-center">
            <p className="text-sm text-muted-foreground">
              {note || "This original is a binary file (e.g. a PDF); switch to Denoised for the extracted text."}
            </p>
            <Button asChild variant="outline" size="sm">
              <a href={sourceRawUrl(brainId, sourceId)} download>
                <Download className="size-3.5" aria-hidden /> Download the original
              </a>
            </Button>
          </div>
        ) : !data.text ? (
          <p className="py-6 text-center text-sm text-muted-foreground">
            {note || "Nothing to show for this view."}
          </p>
        ) : data.format === "markdown" ? (
          <div className="text-[14.5px] leading-[1.65] text-ink-soft">
            <Markdown>{data.text}</Markdown>
          </div>
        ) : (
          <pre className="raw-pre max-w-full overflow-x-auto whitespace-pre-wrap break-words font-mono text-[13px] leading-[1.6] text-ink-soft">
            {data.text}
          </pre>
        )}
      </div>

      {/* The reader footnote — the fallback/degradation note from the endpoint if present, else the
          calm default per variant. Suppressed when the body already surfaced the note (binary/empty)
          so it never reads twice, and while loading/errored (the body carries that state). */}
      {!isLoading && !isError && data && !bodyIsNote && (
        <p className="mt-3 text-[11.5px] text-muted-foreground">
          {note ? (
            note
          ) : variant === "raw" ? (
            "The original file exactly as it landed — headers, boilerplate, transcription noise and all. Your source of truth stays untouched on disk."
          ) : (
            "The cleaned text stoa extracted — the same text the graph is built from. Toggle to Raw to see the untouched original."
          )}
        </p>
      )}
    </>
  );
}
