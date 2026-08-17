import { describe, expect, it } from "vitest";
import { connectionPaths } from "./paths";
import { CLIENTS } from "./registry";
import type { ClientEntry } from "./types";

const byId = (id: string): ClientEntry => {
  const c = CLIENTS.find((x) => x.id === id);
  if (!c) throw new Error(`no client ${id}`);
  return c;
};

describe("connectionPaths — derived, not duplicated", () => {
  it("claude-ai → a single remote path (public-only, no PAT, no stdio)", () => {
    const paths = connectionPaths(byId("claude-ai"));
    expect(paths).toEqual([
      { kind: "remote", reachability: "public-only", methods: byId("claude-ai").install, needsPat: false },
    ]);
    // OAuth-only web client → no local-stdio path.
    expect(paths.some((p) => p.kind === "local-stdio")).toBe(false);
  });

  it("cursor → a single remote path (reachability any, needsPat true), no stdio", () => {
    const c = byId("cursor");
    const paths = connectionPaths(c);
    expect(paths).toEqual([
      { kind: "remote", reachability: "any", methods: c.install, needsPat: true },
    ]);
  });

  it("claude-code → local-stdio FIRST, then remote (any, needsPat true)", () => {
    const c = byId("claude-code");
    const paths = connectionPaths(c);
    expect(paths).toEqual([
      { kind: "local-stdio", command: "stoa", args: ["mcp"] },
      { kind: "remote", reachability: "any", methods: c.install, needsPat: true },
    ]);
  });

  it("openclaw → local-stdio FIRST, then remote (any, needsPat true)", () => {
    const c = byId("openclaw");
    const paths = connectionPaths(c);
    expect(paths).toEqual([
      { kind: "local-stdio", command: "stoa", args: ["mcp"] },
      { kind: "remote", reachability: "any", methods: c.install, needsPat: true },
    ]);
  });

  it("chatgpt → a single remote path (public-only, OAuth-only ⇒ needsPat false)", () => {
    const c = byId("chatgpt");
    expect(connectionPaths(c)).toEqual([
      { kind: "remote", reachability: "public-only", methods: c.install, needsPat: false },
    ]);
  });

  it("amazon-quick → a single remote path (public-only, header/PAT ui-steps ⇒ needsPat TRUE via needsToken)", () => {
    // Quick's Remote-MCP dialog authenticates by a static `Authorization: Bearer <PAT>` header the
    // user pastes into its Headers field — so its ui-steps CONSUME a token (flagged `needsToken`),
    // and the wizard must offer the inline mint control. This is NOT an OAuth-consent ui-steps client.
    const c = byId("amazon-quick");
    expect(connectionPaths(c)).toEqual([
      { kind: "remote", reachability: "public-only", methods: c.install, needsPat: true },
    ]);
  });

  it("ui-steps needsPat is driven by the explicit `needsToken` flag: quick (header/PAT) → TRUE, chatgpt (OAuth consent) → FALSE", () => {
    // The key distinction: an OAuth-consent ui-steps client (ChatGPT) mints NOTHING — its steps are a
    // browser sign-in, no field to paste a token → needsPat FALSE. A header/PAT ui-steps client (Quick)
    // pastes a minted PAT into a header field → its ui-steps carry `needsToken: true` → needsPat TRUE.
    // needsPat reflects what the RENDERED steps consume, made explicit (not inferred from authMethods).
    const quick = connectionPaths(byId("amazon-quick")).find((p) => p.kind === "remote");
    const chatgpt = connectionPaths(byId("chatgpt")).find((p) => p.kind === "remote");
    expect(quick?.kind).toBe("remote");
    expect(chatgpt?.kind).toBe("remote");
    if (quick?.kind === "remote") {
      expect(quick.methods.every((m) => m.kind === "ui-steps")).toBe(true);
      expect(quick.methods.some((m) => m.kind === "ui-steps" && m.needsToken === true)).toBe(true);
      expect(quick.needsPat).toBe(true); // a token-consuming (header/PAT) ui-steps client
    }
    if (chatgpt?.kind === "remote") {
      expect(chatgpt.methods.every((m) => m.kind === "ui-steps")).toBe(true);
      expect(chatgpt.methods.some((m) => m.kind === "ui-steps" && m.needsToken === true)).toBe(false);
      expect(chatgpt.needsPat).toBe(false); // OAuth browser consent — mints nothing
    }
  });

  it("needsPat = whether a rendered method consumes a PAT (config-file / cli-command, OR a `needsToken` ui-steps)", () => {
    // config-file / cli-command embed `Bearer {{pat}}`; a `needsToken` ui-steps (Quick) tells the user
    // to paste a minted PAT into a header → all consume a token → needsPat true. Plain ui-steps (OAuth
    // browser flow) and deeplink (tokenless by invariant) → needsPat false.
    for (const c of CLIENTS) {
      const remote = connectionPaths(c).find((p) => p.kind === "remote");
      if (remote?.kind !== "remote") continue;
      const embedsToken = remote.methods.some(
        (m) => m.kind === "config-file" || m.kind === "cli-command" || (m.kind === "ui-steps" && m.needsToken === true),
      );
      expect(remote.needsPat, `${c.id}: needsPat must equal 'has a token-consuming method'`).toBe(embedsToken);
    }
  });

  it("wizard's remote-path needsPat AGREES with the ConnectDialog usesPat gate for EVERY client", () => {
    // ConnectDialog gates its token control on `authMethods[0] === "pat"`. After deriving needsPat from
    // the rendered methods (incl. the `needsToken` ui-steps signal), the two surfaces AGREE per-client
    // for every current client — including amazon-quick, which used to be the sole divergence (its
    // header/PAT Remote form makes both true now).
    for (const c of CLIENTS) {
      const remote = connectionPaths(c).find((p) => p.kind === "remote");
      if (remote?.kind !== "remote") continue;
      const dialogUsesPat = c.authMethods[0] === "pat";
      expect(remote.needsPat, `${c.id}: wizard needsPat must equal dialog usesPat`).toBe(dialogUsesPat);
    }
  });

  it("a hypothetical stdio-only client (no non-stdio install) → local-stdio ONLY, no remote", () => {
    const stdioOnly: ClientEntry = {
      id: "x", name: "X", icon: byId("hermes").icon, category: "agent",
      authMethods: ["pat"], install: [], stdio: { command: "stoa", args: ["mcp"] },
      reachability: "any", caveats: [], docSlug: "x",
    };
    expect(connectionPaths(stdioOnly)).toEqual([
      { kind: "local-stdio", command: "stoa", args: ["mcp"] },
    ]);
  });

  it("every client has at least one path (no client is unreachable)", () => {
    for (const c of CLIENTS) expect(connectionPaths(c).length).toBeGreaterThan(0);
  });
});
