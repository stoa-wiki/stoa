import { describe, expect, it } from "vitest";
import { CLIENTS } from "./registry";
import { connectionPaths } from "./paths";
import { isLocalCapable, resolveConnect, type ResolveResult, type StoaOriginKind } from "./resolve";
import type { ClientEntry } from "./types";

const byId = (id: string): ClientEntry => {
  const c = CLIENTS.find((x) => x.id === id);
  if (!c) throw new Error(`no client ${id}`);
  return c;
};

const ORIGINS: StoaOriginKind[] = ["local", "public"];

// The EXPECTED 20-cell compatibility matrix (10 clients × {local, public}).
// This is the correctness core — "never show a dead path" is proven here, in a pure function.
// Shorthand for the expected outcome of each cell.
type Expected =
  | { kind: "ready"; path: "remote" | "local-stdio" }
  | { kind: "choose-path"; recommended: "remote" | "local-stdio"; pathKinds: Array<"remote" | "local-stdio"> }
  | { kind: "incompatible" };

const MATRIX: Record<string, Record<StoaOriginKind, Expected>> = {
  // stdio + remote(any) — local client: choose on local stoa (rec stdio), remote on public stoa.
  "claude-code": {
    local: { kind: "choose-path", recommended: "local-stdio", pathKinds: ["local-stdio", "remote"] },
    public: { kind: "ready", path: "remote" },
  },
  openclaw: {
    local: { kind: "choose-path", recommended: "local-stdio", pathKinds: ["local-stdio", "remote"] },
    public: { kind: "ready", path: "remote" },
  },
  hermes: {
    local: { kind: "choose-path", recommended: "local-stdio", pathKinds: ["local-stdio", "remote"] },
    public: { kind: "ready", path: "remote" },
  },
  // remote(any) only — local editors: reach localhost OR a public URL → always ready(remote).
  cursor: {
    local: { kind: "ready", path: "remote" },
    public: { kind: "ready", path: "remote" },
  },
  vscode: {
    local: { kind: "ready", path: "remote" },
    public: { kind: "ready", path: "remote" },
  },
  windsurf: {
    local: { kind: "ready", path: "remote" },
    public: { kind: "ready", path: "remote" },
  },
  kiro: {
    local: { kind: "ready", path: "remote" },
    public: { kind: "ready", path: "remote" },
  },
  // remote(public-only) only — cloud clients: incompatible on local stoa (the live bug), ready on public.
  chatgpt: {
    local: { kind: "incompatible" },
    public: { kind: "ready", path: "remote" },
  },
  "claude-ai": {
    local: { kind: "incompatible" },
    public: { kind: "ready", path: "remote" },
  },
  "amazon-quick": {
    local: { kind: "incompatible" },
    public: { kind: "ready", path: "remote" },
  },
};

describe("resolveConnect — the full 20-cell compatibility matrix", () => {
  it("covers every one of the 10 clients", () => {
    // Guard: if a client is added/removed, this matrix must be updated (no silent gaps).
    expect(new Set(Object.keys(MATRIX))).toEqual(new Set(CLIENTS.map((c) => c.id)));
    expect(CLIENTS.length).toBe(10);
  });

  for (const client of CLIENTS) {
    for (const originKind of ORIGINS) {
      const expected = MATRIX[client.id][originKind];
      it(`${client.id} + ${originKind} → ${expected.kind}`, () => {
        const result = resolveConnect(client, originKind);
        expect(result.kind).toBe(expected.kind);

        if (expected.kind === "ready" && result.kind === "ready") {
          expect(result.path.kind).toBe(expected.path);
        }

        if (expected.kind === "choose-path" && result.kind === "choose-path") {
          expect(result.paths.map((p) => p.kind).sort()).toEqual([...expected.pathKinds].sort());
          expect(result.paths.length).toBeGreaterThan(1);
          expect(result.recommended.kind).toBe(expected.recommended);
          // recommended must be one of the offered paths.
          expect(result.paths).toContain(result.recommended);
        }

        if (expected.kind === "incompatible" && result.kind === "incompatible") {
          expect(result.reason.length).toBeGreaterThan(0);
          // Both remedies must be offered — a fork, never a dead end.
          const remedyKinds = result.remedies.map((r) => r.kind).sort();
          expect(remedyKinds).toEqual(["deploy-public", "pick-local-client"]);
          for (const r of result.remedies) expect(r.label.length).toBeGreaterThan(0);
        }
      });
    }
  }
});

describe("resolveConnect — the load-bearing cells (the user's live bugs, now under test)", () => {
  it("chatgpt + local → incompatible, both remedies, reason names the public URL need", () => {
    const r = resolveConnect(byId("chatgpt"), "local");
    expect(r.kind).toBe("incompatible");
    if (r.kind !== "incompatible") throw new Error("unreachable");
    expect(r.reason).toMatch(/public URL/i);
    expect(r.remedies.map((x) => x.kind).sort()).toEqual(["deploy-public", "pick-local-client"]);
  });

  it("chatgpt + public → ready(remote)", () => {
    const r = resolveConnect(byId("chatgpt"), "public");
    expect(r.kind).toBe("ready");
    if (r.kind === "ready") expect(r.path.kind).toBe("remote");
  });

  it("claude-ai + local → incompatible; + public → ready(remote)", () => {
    expect(resolveConnect(byId("claude-ai"), "local").kind).toBe("incompatible");
    const pub = resolveConnect(byId("claude-ai"), "public");
    expect(pub.kind).toBe("ready");
    if (pub.kind === "ready") expect(pub.path.kind).toBe("remote");
  });

  it("amazon-quick + local → incompatible; + public → ready(remote)", () => {
    expect(resolveConnect(byId("amazon-quick"), "local").kind).toBe("incompatible");
    const pub = resolveConnect(byId("amazon-quick"), "public");
    expect(pub.kind).toBe("ready");
    if (pub.kind === "ready") expect(pub.path.kind).toBe("remote");
  });

  it("cursor + local and + public → ready(remote) both (reachability any)", () => {
    for (const o of ORIGINS) {
      const r = resolveConnect(byId("cursor"), o);
      expect(r.kind).toBe("ready");
      if (r.kind === "ready") expect(r.path.kind).toBe("remote");
    }
  });

  it("claude-code + local → choose-path (recommend local-stdio); + public → ready(remote)", () => {
    const loc = resolveConnect(byId("claude-code"), "local");
    expect(loc.kind).toBe("choose-path");
    if (loc.kind === "choose-path") {
      expect(loc.recommended.kind).toBe("local-stdio");
      expect(loc.paths.map((p) => p.kind).sort()).toEqual(["local-stdio", "remote"]);
    }
    const pub = resolveConnect(byId("claude-code"), "public");
    expect(pub.kind).toBe("ready");
    if (pub.kind === "ready") expect(pub.path.kind).toBe("remote");
  });

  it("openclaw + local → choose-path (rec local-stdio); + public → ready(remote)", () => {
    const loc = resolveConnect(byId("openclaw"), "local");
    expect(loc.kind).toBe("choose-path");
    if (loc.kind === "choose-path") expect(loc.recommended.kind).toBe("local-stdio");
    expect(resolveConnect(byId("openclaw"), "public").kind).toBe("ready");
  });

  it("hermes + local → choose-path (rec local-stdio); + public → ready(remote)", () => {
    const loc = resolveConnect(byId("hermes"), "local");
    expect(loc.kind).toBe("choose-path");
    if (loc.kind === "choose-path") expect(loc.recommended.kind).toBe("local-stdio");
    expect(resolveConnect(byId("hermes"), "public").kind).toBe("ready");
  });

  it("windsurf / vscode / kiro + local → ready(remote) (no stdio, reachability any)", () => {
    for (const id of ["windsurf", "vscode", "kiro"]) {
      const r = resolveConnect(byId(id), "local");
      expect(r.kind).toBe("ready");
      if (r.kind === "ready") expect(r.path.kind).toBe("remote");
    }
  });
});

describe("resolveConnect — total-function + anti-false-incompatible invariants", () => {
  it("is a total function: every (client × origin) returns one of the three kinds, never throws", () => {
    const kinds = new Set<ResolveResult["kind"]>();
    for (const client of CLIENTS) {
      for (const originKind of ORIGINS) {
        const r = resolveConnect(client, originKind);
        expect(["ready", "choose-path", "incompatible"]).toContain(r.kind);
        kinds.add(r.kind);
      }
    }
    // All three outcomes actually occur across the matrix (the resolver is exercised, not degenerate).
    expect(kinds).toEqual(new Set(["ready", "choose-path", "incompatible"]));
  });

  it("never returns incompatible when a viable path actually exists (anti-false-incompatible guard)", () => {
    for (const client of CLIENTS) {
      for (const originKind of ORIGINS) {
        const r = resolveConnect(client, originKind);
        // Recompute viability independently and cross-check the verdict.
        const paths = connectionPaths(client);
        const anyViable = paths.some((p) =>
          p.kind === "local-stdio"
            ? originKind === "local"
            : p.reachability === "any" || originKind === "public",
        );
        if (r.kind === "incompatible") {
          expect(anyViable).toBe(false);
        } else {
          expect(anyViable).toBe(true);
        }
      }
    }
  });

  it(">1 viable path (choose-path) ONLY ever arises for a local client on a LOCAL stoa (stdio vs remote)", () => {
    // Confirms the design claim: with the current 11 clients, the only >1-viable cell is
    // a client that has BOTH a local-stdio path AND a reachability-any remote path, on a LOCAL stoa.
    for (const client of CLIENTS) {
      for (const originKind of ORIGINS) {
        const r = resolveConnect(client, originKind);
        if (r.kind === "choose-path") {
          expect(originKind).toBe("local");
          const kinds = r.paths.map((p) => p.kind).sort();
          expect(kinds).toEqual(["local-stdio", "remote"]);
        }
      }
    }
  });

  it("isLocalCapable (FIX 4): true iff the client is NOT incompatible on a local stoa (excludes the cloud-only set)", () => {
    // The cloud-only clients (no stdio + public-only remote) can't reach a localhost stoa → excluded.
    for (const id of ["chatgpt", "claude-ai", "amazon-quick"]) {
      expect(isLocalCapable(byId(id)), `${id} must be excluded from the local-filtered Q1`).toBe(false);
    }
    // Every local editor / stdio agent CAN work with a local stoa → included.
    for (const id of ["claude-code", "cursor", "vscode", "windsurf", "kiro", "openclaw", "hermes"]) {
      expect(isLocalCapable(byId(id)), `${id} must be included in the local-filtered Q1`).toBe(true);
    }
    // It agrees exactly with the resolver verdict for every client.
    for (const c of CLIENTS) {
      expect(isLocalCapable(c)).toBe(resolveConnect(c, "local").kind !== "incompatible");
    }
  });

  it("incompatible cells are EXACTLY the cloud-client + local-stoa set", () => {
    const incompatible: string[] = [];
    for (const client of CLIENTS) {
      for (const originKind of ORIGINS) {
        if (resolveConnect(client, originKind).kind === "incompatible") {
          incompatible.push(`${client.id}+${originKind}`);
        }
      }
    }
    expect(incompatible.sort()).toEqual(
      ["amazon-quick+local", "chatgpt+local", "claude-ai+local"].sort(),
    );
  });
});
