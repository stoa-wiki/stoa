import { useCallback, useSyncExternalStore } from "react";

/**
 * Lightweight per-brain usage tracking ("auto-select the most-used brain so the user doesn't
 * re-pick each session"). The simplest honest approach: a localStorage map of `brainId → { count,
 * lastOpened }` bumped whenever a brain is opened. `mostUsedBrainId` returns the best pick — highest
 * open-count, tie-broken by most-recently-opened — so the homepage + top-bar selector can default to
 * the brain the user actually works in, with zero server state and no new API.
 *
 * Resilient by design: a blocked/absent/corrupt localStorage degrades to "no usage recorded" (the
 * caller falls back to the first brain), never throws, and never blocks the UI.
 */
const KEY = "stoa.brainUsage.v1";

export interface BrainUse {
  count: number;
  lastOpened: number; // epoch ms
}
export type UsageMap = Record<string, BrainUse>;

// A tiny external store so every consumer re-renders when usage changes (multiple selectors + the
// top-bar pill share one source of truth). Writes go through here so subscribers stay in sync.
const listeners = new Set<() => void>();
let cache: UsageMap | null = null;

function readRaw(): UsageMap {
  if (cache) return cache;
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(KEY) : null;
    cache = raw ? (JSON.parse(raw) as UsageMap) : {};
  } catch {
    cache = {};
  }
  return cache!;
}

function writeRaw(next: UsageMap) {
  cache = next;
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    /* storage full / blocked (private mode) — keep the in-memory cache, degrade gracefully */
  }
  listeners.forEach((l) => l());
}

/** Record that a brain was opened — bumps its count and stamps lastOpened. Safe to call anywhere. */
export function recordBrainUse(brainId: string) {
  if (!brainId) return;
  const cur = readRaw();
  const prev = cur[brainId] ?? { count: 0, lastOpened: 0 };
  writeRaw({ ...cur, [brainId]: { count: prev.count + 1, lastOpened: Date.now() } });
}

/** The most-used brain among `available` ids (highest count, then most-recent). Undefined when no
 *  usage overlaps the available brains — the caller then falls back to the first brain. */
export function pickMostUsed(usage: UsageMap, available: string[]): string | undefined {
  let best: string | undefined;
  let bestScore = -1;
  let bestTime = -1;
  for (const id of available) {
    const u = usage[id];
    if (!u) continue;
    if (u.count > bestScore || (u.count === bestScore && u.lastOpened > bestTime)) {
      best = id;
      bestScore = u.count;
      bestTime = u.lastOpened;
    }
  }
  return best;
}

function subscribe(cb: () => void) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

/** React hook: the live usage map + a stable recorder. Re-renders on any recorded use. */
export function useBrainUsage() {
  const usage = useSyncExternalStore(subscribe, readRaw, () => ({}) as UsageMap);
  const record = useCallback((id: string) => recordBrainUse(id), []);
  return { usage, record };
}

/** Test-only reset of the in-memory cache + store (localStorage is cleared by the test harness). */
export function __resetBrainUsageForTests() {
  cache = null;
  listeners.forEach((l) => l());
}
