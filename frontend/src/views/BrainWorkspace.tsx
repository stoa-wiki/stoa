import { useEffect, useRef } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { motion } from "motion/react";
import { Loader2 } from "lucide-react";
import { getBrain } from "../api/client";
import { useBrainState } from "../state/BrainContext";
import { BRAIN_TABS, type BrainTab } from "../components/layout/BrainTabStrip";
import { InteractTab } from "./brain/InteractTab";
import { MaintenancePanel } from "./brain/MaintenancePanel";
import { SettingsTab } from "./brain/SettingsTab";
import { IngestView } from "./IngestView";
import { WikiView } from "./WikiView";

const VALID_TABS = new Set<string>(BRAIN_TABS.map((t) => t.id));

/**
 * The brain workspace — the design's 4-tab shell (Interact · Ingest · Wiki · Settings). The tab
 * STRIP itself now lives in the AppShell (the shared `BrainTabStrip`, rendered app-wide below the
 * top bar) so its placement is consistent everywhere — this view just reads the active tab from the
 * URL (?tab=…) and renders the matching content. Deep links + Back work; a magic-link ?upload=1 (the
 * MCP remote-ingest handoff) lands on Ingest. Each tab is a reskin over shipped APIs; models +
 * maintenance are folded into Settings.
 */
export function BrainWorkspace() {
  const { id, conceptId } = useParams<{ id: string; conceptId?: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { setActiveBrainId } = useBrainState();

  // Reused Ingest/Wiki tabs read activeBrainId from context — scope on mount. Keep the setter in a
  // ref so the effect depends only on `id` (the context setter is recreated each render → depending
  // on it would loop). Same trap the old workspace documented.
  const setActiveRef = useRef(setActiveBrainId);
  setActiveRef.current = setActiveBrainId;
  useEffect(() => {
    if (id) setActiveRef.current(id);
  }, [id]);

  const { data: brain, isError } = useQuery({
    queryKey: ["brain", id],
    queryFn: () => getBrain(id!),
    enabled: !!id,
  });

  // Which tab is showing. A concept deep-link (/brains/:id/wiki/concepts/:conceptId) carries no
  // ?tab= — but it's inherently a Wiki route, so its presence forces the Wiki tab (WikiView then
  // reads :conceptId and opens the reading workspace). Otherwise: ?upload=1 (an old magic link)
  // means Ingest; else ?tab=…; default Interact. The tab STRIP (which sets ?tab) is the shared
  // BrainTabStrip in the AppShell; this view is read-only on the param.
  const upload = searchParams.get("upload") === "1";
  const tabParam = searchParams.get("tab");
  const tab: BrainTab = conceptId
    ? "wiki"
    : upload
      ? "ingest"
      : VALID_TABS.has(tabParam ?? "")
        ? (tabParam as BrainTab)
        : "interact";

  if (!id) return null;

  if (isError) {
    return (
      <div className="mx-auto max-w-md px-6 py-16 text-center">
        <p className="text-sm text-destructive">Couldn't load this brain.</p>
        <button className="mt-3 text-sm text-primary hover:underline" onClick={() => navigate("/")}>
          Back to your brains
        </button>
      </div>
    );
  }

  return (
    <div className="flex min-h-[calc(100vh-56px)] flex-col">
      {/* The tab strip is the shared BrainTabStrip in the AppShell (consistent placement app-wide);
          this view renders only the active tab's content. */}
      <main className="flex-1">
        {!brain ? (
          <div className="flex justify-center py-16">
            <Loader2 className="size-6 animate-spin text-muted-foreground" aria-hidden />
          </div>
        ) : (
          <motion.div key={tab} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.16 }}>
            {tab === "interact" && <InteractTab brain={brain} />}
            {tab === "ingest" && <IngestView />}
            {tab === "wiki" && <WikiView brainId={id} />}
            {tab === "health" && <MaintenancePanel brain={brain} />}
            {tab === "settings" && <SettingsTab brain={brain} />}
          </motion.div>
        )}
      </main>
    </div>
  );
}
