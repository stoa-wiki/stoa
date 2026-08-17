import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";

export interface BrainState {
  activeBrainId: string | null;
  combinedBrainIds: string[];   // extra brains to combine with the active one
  // Per-request chat model override (a litellm provider/model id). Empty = use the brain's
  // configured chat model (send nothing). Set when the user picks a model in the chat selector.
  model: string;
  setActiveBrainId: (id: string) => void;
  toggleCombined: (id: string) => void;
  setModel: (m: string) => void;
  // Composer "+" hand-off: files the user picked IN PLACE via the composer's real file
  // input, staged here for the Ingest tab to consume into its denoise/review flow. The picker never
  // navigates on its own; the Ingest tab drains this once (consumePendingFiles) so a reload/re-mount
  // never re-queues stale files.
  pendingIngestFiles: File[];
  stagePendingFiles: (files: File[]) => void;
  consumePendingFiles: () => File[];
}

const Ctx = createContext<BrainState | null>(null);

export function BrainProvider({ children }: { children: ReactNode }) {
  const [activeBrainId, setActiveId] = useState<string | null>(null);
  const [combinedBrainIds, setCombined] = useState<string[]>([]);
  const [model, setModel] = useState("");  // "" = brain default (no per-request override)
  const [pendingIngestFiles, setPendingFiles] = useState<File[]>([]);
  const pendingRef = useRef<File[]>([]);

  // Selecting a brain as active also drops it from the combined set, so it can't be
  // sent twice (once as the primary brain, once in also_brain_ids).
  const setActiveBrainId = (id: string) => {
    setActiveId(id);
    setCombined((prev) => prev.filter((x) => x !== id));
  };

  const toggleCombined = (id: string) =>
    setCombined((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const stagePendingFiles = useCallback((files: File[]) => {
    pendingRef.current = files;
    setPendingFiles(files);
  }, []);
  // Drain-once: return the staged files and clear them, so the Ingest tab queues them exactly once.
  // A ref holds the authoritative value so the drain reads synchronously (a state read would lag).
  const consumePendingFiles = useCallback(() => {
    const taken = pendingRef.current;
    pendingRef.current = [];
    setPendingFiles([]);
    return taken;
  }, []);

  return (
    <Ctx.Provider value={{ activeBrainId, combinedBrainIds, model,
      setActiveBrainId, toggleCombined, setModel,
      pendingIngestFiles, stagePendingFiles, consumePendingFiles }}>
      {children}
    </Ctx.Provider>
  );
}

export function useBrainState(): BrainState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useBrainState must be used within BrainProvider");
  return v;
}
