import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

/**
 * Runtime theme toggle for stoa's dark ⇄ light "Paper" themes.
 *
 * Design (plain-language):
 *   - "theme" is what the USER chose: "dark", "light", or "system" (= follow the OS).
 *   - "resolvedTheme" is what's actually SHOWING right now — "system" resolves to the
 *     OS preference, so it's always concretely "dark" or "light".
 *   - We toggle the `.dark` class on <html> (shadcn's convention). We also mirror a
 *     `data-theme` attribute (the design's convention) so ported design CSS keeps
 *     working — bridging the two worlds.
 *   - The choice persists in localStorage. If storage is unavailable (private mode,
 *     quota, blocked), we degrade to system preference and never throw — a toggle must
 *     never crash the app.
 *   - No FOUC: an inline pre-paint script in index.html sets the class before React
 *     mounts; this provider then adopts that same state, so nothing flashes.
 */

export type ThemeChoice = "dark" | "light" | "system";
export type ResolvedTheme = "dark" | "light";

export const STORAGE_KEY = "stoa-theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

/** Does the OS currently prefer dark? Guards against a missing matchMedia. */
export function systemPrefersDark(): boolean {
  try {
    return typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia(DARK_QUERY).matches
      : true; // stoa's brand default is dark when we can't tell.
  } catch {
    return true;
  }
}

/** Resolve a user choice to a concrete theme, given the OS preference. */
export function resolveTheme(choice: ThemeChoice, prefersDark: boolean): ResolvedTheme {
  if (choice === "dark") return "dark";
  if (choice === "light") return "light";
  return prefersDark ? "dark" : "light";
}

/** Read a persisted choice, tolerating unavailable/garbage storage. */
export function readStoredTheme(): ThemeChoice | null {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    if (v === "dark" || v === "light" || v === "system") return v;
    return null;
  } catch {
    return null;
  }
}

/** Persist a choice; "system" clears the override. Never throws. */
function writeStoredTheme(choice: ThemeChoice): void {
  try {
    if (choice === "system") localStorage.removeItem(STORAGE_KEY);
    else localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    /* storage unavailable — in-memory state still drives the UI this session. */
  }
}

/** Apply the resolved theme to <html>: the .dark class + a mirrored data-theme. */
export function applyThemeClass(resolved: ResolvedTheme): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  root.classList.toggle("dark", resolved === "dark");
  root.setAttribute("data-theme", resolved);
}

interface ThemeContextValue {
  /** The user's choice: dark / light / system. */
  theme: ThemeChoice;
  /** What's actually rendered right now (system resolved to dark|light). */
  resolvedTheme: ResolvedTheme;
  /** Set an explicit choice (or "system" to follow the OS). */
  setTheme: (choice: ThemeChoice) => void;
  /** Flip the CURRENTLY-SHOWING theme to its opposite and pin it explicitly. */
  toggleTheme: () => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemeChoice>(() => readStoredTheme() ?? "system");
  const [prefersDark, setPrefersDark] = useState<boolean>(() => systemPrefersDark());

  const resolvedTheme = resolveTheme(theme, prefersDark);

  // Keep the OS-preference in sync while the user is on "system".
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    let mql: MediaQueryList;
    try {
      mql = window.matchMedia(DARK_QUERY);
    } catch {
      return;
    }
    const onChange = (e: MediaQueryListEvent) => setPrefersDark(e.matches);
    // Older Safari uses addListener/removeListener.
    if (typeof mql.addEventListener === "function") mql.addEventListener("change", onChange);
    else if (typeof mql.addListener === "function") mql.addListener(onChange);
    return () => {
      if (typeof mql.removeEventListener === "function") mql.removeEventListener("change", onChange);
      else if (typeof mql.removeListener === "function") mql.removeListener(onChange);
    };
  }, []);

  // Apply to <html> whenever the resolved theme changes.
  useEffect(() => {
    applyThemeClass(resolvedTheme);
  }, [resolvedTheme]);

  const setTheme = useCallback((choice: ThemeChoice) => {
    setThemeState(choice);
    writeStoredTheme(choice);
  }, []);

  const toggleTheme = useCallback(() => {
    setThemeState((prev) => {
      const currentlyDark = resolveTheme(prev, systemPrefersDark()) === "dark";
      const next: ThemeChoice = currentlyDark ? "light" : "dark";
      writeStoredTheme(next);
      return next;
    });
  }, []);

  const value = useMemo<ThemeContextValue>(
    () => ({ theme, resolvedTheme, setTheme, toggleTheme }),
    [theme, resolvedTheme, setTheme, toggleTheme],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) {
    throw new Error("useTheme must be used within a <ThemeProvider>");
  }
  return ctx;
}
