import { FileText, Layers, ListChecks, Search, Shuffle, Sparkles, Waypoints } from "lucide-react";

/**
 * Plain-language metadata for the REAL retrieval-trace stage ids the backend emits. The
 * backend stage names are the source of truth (vector | lexical | fuse | gate | rerank | graph_walk
 * | assemble — see backend/stoa/retrieval/pipeline.py). We NEVER invent stages; an unknown name
 * falls back to a titled label so a new backend stage still renders truthfully rather than being
 * dropped. Each stage gets an icon + a one-line "what this did" for the "how stoa found this" drawer.
 */
export const TRACE_STAGE_META: Record<string, { label: string; icon: typeof Search; blurb: string }> = {
  vector: {
    label: "Searched by meaning",
    icon: Search,
    blurb:
      "Turned your question into an embedding and found passages whose meaning is closest — so it catches ideas even when the wording differs.",
  },
  lexical: {
    label: "Searched by keyword",
    icon: FileText,
    blurb:
      "Ran a full-text search for the exact terms you used, so specific names, codes, and jargon aren't missed by meaning-search alone.",
  },
  fuse: {
    label: "Merged the results",
    icon: Shuffle,
    blurb:
      "Combined the meaning and keyword hits into one shortlist, ranked by how often and how highly each passage appeared (reciprocal-rank fusion).",
  },
  gate: {
    label: "Decided what to run",
    icon: Sparkles,
    blurb:
      "A quick confidence check: when the shortlist already agrees strongly, it skips the heavier re-ranking and graph steps instead of spending time on them.",
  },
  rerank: {
    label: "Re-ranked the best",
    icon: ListChecks,
    blurb:
      "A slower, more careful model re-read each shortlisted passage against your question and re-ordered them so the most relevant lead.",
  },
  graph_walk: {
    label: "Walked the knowledge graph",
    icon: Waypoints,
    blurb:
      "Started from the top passages and followed links between related concepts to pull in connected facts a flat search would miss.",
  },
  assemble: {
    label: "Assembled the context",
    icon: Layers,
    blurb:
      "Packed the strongest passages into the context window (within the token budget) that the answer was then written from.",
  },
};

export function stageMeta(name: string) {
  return (
    TRACE_STAGE_META[name] ?? {
      label: name.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
      icon: Sparkles,
      blurb: "",
    }
  );
}
