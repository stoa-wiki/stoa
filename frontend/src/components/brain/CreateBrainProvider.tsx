import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { CreateBrainDialog } from "./CreateBrainDialog";

/**
 * App-wide handle to open the shared "Create a brain" popup from anywhere (the brain-switch
 * dropdown's "+ Create new"; the homepage keeps its own inline copy). The dialog is mounted ONCE
 * here so a single instance serves every trigger. Safe outside the provider (no-op) so isolated
 * component tests don't need to wrap it.
 */
type CreateBrainContextValue = {
  openCreateBrain: () => void;
};

const Ctx = createContext<CreateBrainContextValue | null>(null);

export function useCreateBrain(): CreateBrainContextValue {
  return useContext(Ctx) ?? { openCreateBrain: () => {} };
}

export function CreateBrainProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const openCreateBrain = useCallback(() => setOpen(true), []);

  return (
    <Ctx.Provider value={{ openCreateBrain }}>
      {children}
      <CreateBrainDialog open={open} onOpenChange={setOpen} />
    </Ctx.Provider>
  );
}
