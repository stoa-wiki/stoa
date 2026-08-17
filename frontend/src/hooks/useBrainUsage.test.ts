import { describe, it, expect, beforeEach } from "vitest";
import {
  __resetBrainUsageForTests, pickMostUsed, recordBrainUse, type UsageMap,
} from "./useBrainUsage";

beforeEach(() => {
  localStorage.clear();
  __resetBrainUsageForTests();
});

describe("useBrainUsage — most-used brain tracking", () => {
  it("pickMostUsed returns the highest-count brain among the available ids", () => {
    const usage: UsageMap = {
      a: { count: 1, lastOpened: 100 },
      b: { count: 5, lastOpened: 50 },
      c: { count: 3, lastOpened: 200 },
    };
    expect(pickMostUsed(usage, ["a", "b", "c"])).toBe("b");
  });

  it("ties on count break by most-recently-opened", () => {
    const usage: UsageMap = {
      a: { count: 2, lastOpened: 100 },
      b: { count: 2, lastOpened: 300 },
    };
    expect(pickMostUsed(usage, ["a", "b"])).toBe("b");
  });

  it("ignores brains not in the available set (a deleted brain never wins)", () => {
    const usage: UsageMap = { gone: { count: 99, lastOpened: 1 }, a: { count: 1, lastOpened: 2 } };
    expect(pickMostUsed(usage, ["a"])).toBe("a");
  });

  it("returns undefined when no available brain has recorded usage (caller falls back to first)", () => {
    expect(pickMostUsed({}, ["a", "b"])).toBeUndefined();
  });

  it("recordBrainUse bumps the count and persists so the next pick prefers it", () => {
    recordBrainUse("x");
    recordBrainUse("x");
    recordBrainUse("y");
    // Read back through a fresh pick — x has 2 opens, y has 1.
    const raw = JSON.parse(localStorage.getItem("stoa.brainUsage.v1")!) as UsageMap;
    expect(raw.x.count).toBe(2);
    expect(raw.y.count).toBe(1);
    expect(pickMostUsed(raw, ["x", "y"])).toBe("x");
  });
});
