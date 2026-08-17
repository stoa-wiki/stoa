import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { listBrains } from "@/api/client";
import { useOnboarding } from "@/hooks/useOnboarding";
import { WelcomeTour } from "./WelcomeTour";
import { GuidedSetup } from "./GuidedSetup";

type OnboardingContextValue = {
  /** Re-open the guided setup on demand (from ⌘K or Home's "Quick setup"). */
  openGuide: () => void;
  /** Re-open the welcome tour (the "what is stoa" explainer). */
  openTour: () => void;
};

const OnboardingContext = createContext<OnboardingContextValue | null>(null);

/** Access the onboarding re-open handles (⌘K, Home). Safe outside the provider (no-op). */
export function useOnboardingControls(): OnboardingContextValue {
  return useContext(OnboardingContext) ?? { openGuide: () => {}, openTour: () => {} };
}

/**
 * The onboarding orchestrator — decides whether to show the first-run onboarding, and exposes handles to
 * re-open it. First-run trigger: the user hasn't completed onboarding (SERVER-SIDE flag)
 * AND has no brains yet — the classic "empty, new user" signal. We wait until BOTH the server
 * onboarding flag and the brain list have settled before deciding, so we never flash the tour at a
 * returning user mid-load (the localStorage cache also suppresses the flash). Welcome → Set me up →
 * GuidedSetup; skipping/finishing either records completion server-side so it never re-appears after
 * a cache clear. Always skippable, never blocks the app.
 */
export function OnboardingManager({ children }: { children: React.ReactNode }) {
  const { completed, settled, complete } = useOnboarding();
  const brains = useQuery({ queryKey: ["brains"], queryFn: listBrains });

  const [tourOpen, setTourOpen] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const [autoTriggered, setAutoTriggered] = useState(false);

  // First-run auto-trigger: fire once, only when we're SURE the user is new (not completed + no
  // brains) and both signals have loaded.
  useEffect(() => {
    if (autoTriggered) return;
    if (!settled || brains.isLoading) return;
    if (!completed && (brains.data?.length ?? 0) === 0) {
      setTourOpen(true);
    }
    setAutoTriggered(true);
  }, [autoTriggered, settled, completed, brains.isLoading, brains.data]);

  const openTour = useCallback(() => { setGuideOpen(false); setTourOpen(true); }, []);
  const openGuide = useCallback(() => { setTourOpen(false); setGuideOpen(true); }, []);

  // Skipping or finishing EITHER surface records completion (server-side) — never re-annoy.
  const finishAll = useCallback(() => {
    setTourOpen(false);
    setGuideOpen(false);
    complete();
  }, [complete]);

  return (
    <OnboardingContext.Provider value={{ openGuide, openTour }}>
      {children}
      <WelcomeTour
        open={tourOpen}
        onSkip={finishAll}
        onSetup={openGuide}
      />
      <GuidedSetup
        open={guideOpen}
        onClose={finishAll}
        onFinish={finishAll}
      />
    </OnboardingContext.Provider>
  );
}
