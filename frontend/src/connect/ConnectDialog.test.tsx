import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConnectDialog } from "./ConnectDialog";
import { CLIENTS } from "./registry";

// Mock the token API so no network is hit. Typed with the real createToken signature so
// .mock.calls[0][1] (the scope arg) type-checks — scope is the 2nd positional arg ("read"|"write").
const createToken = vi.fn(
  async (_name: string, _scope: string, _brainScope?: string | null, _expiresInDays?: number | null) =>
    ({ id: "t1", token: "stoa_pat_LIVE", last4: "LIVE", scope: _scope }),
);
vi.mock("../api/auth", () => ({ createToken: (...a: Parameters<typeof createToken>) => createToken(...a) }));

const cursor = CLIENTS.find((c) => c.id === "cursor")!;      // a PAT-first client (has a config-file snippet)
const windsurf = CLIENTS.find((c) => c.id === "windsurf")!;  // a second PAT-first client
const chatgpt = CLIENTS.find((c) => c.id === "chatgpt")!;    // OAuth-only
const vscode = CLIENTS.find((c) => c.id === "vscode")!;      // PAT-first with secretInput (${input:stoa-pat})
const kiro = CLIENTS.find((c) => c.id === "kiro")!;          // has a kiro.dev one-click deeplink + a manual config

// Reset (not just clear) so a per-test mockImplementation can't leak; re-establish the LIVE default
// (echoing back the requested scope so the minted row's scope always matches what was asked).
beforeEach(() => {
  createToken.mockReset();
  createToken.mockImplementation(
    async (_name: string, scope: string) => ({ id: "t1", token: "stoa_pat_LIVE", last4: "LIVE", scope }),
  );
});

// Helpers: pick a scope (native radio) and click Generate. The read radio's accessible name is
// "read — ask & look up …" and write's is "write — also add documents …"; neither substring is a
// prefix of the other, so /^read$/-style anchoring isn't needed — /read/i / /write/i disambiguate.
const pickScope = (user: ReturnType<typeof userEvent.setup>, scope: "read" | "write") =>
  user.click(screen.getByRole("radio", { name: new RegExp(scope, "i") }));
const clickGenerate = (user: ReturnType<typeof userEvent.setup>) =>
  user.click(screen.getByRole("button", { name: /generate token/i }));

describe("ConnectDialog", () => {
  it("the dialog carries the read-only-by-default promise + the 5-tool 'what X can do' surface (prototype fidelity)", () => {
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);
    // The calm write-safety promise (prototype's verdigris panel).
    expect(screen.getByText(/read-only by default/i)).toBeInTheDocument();
    expect(screen.getByText(/per brain/i)).toBeInTheDocument();
    // The 5-tool MCP surface (derived from the live manifest).
    expect(screen.getByText(/what cursor can do with stoa/i)).toBeInTheDocument();
    expect(screen.getByText("stoa_ask")).toBeInTheDocument();
    expect(screen.getByText("stoa_ingest_document")).toBeInTheDocument();
  });

  it("does NOT mint on open — shows the <YOUR-STOA-PAT> placeholder, Generate disabled until a scope is picked", () => {
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);
    // The sprawl fix: opening the dialog mints nothing.
    expect(createToken).not.toHaveBeenCalled();
    // The snippet is still readable/copyable — it carries the placeholder, and the live origin.
    expect(screen.getByText(/<YOUR-STOA-PAT>/)).toBeInTheDocument();
    expect(screen.getByText(/demo\.example\.com\/mcp/)).toBeInTheDocument();
    // The scope control renders (both options), with no scope pre-selected…
    expect(screen.getByRole("radio", { name: /read/i })).not.toBeChecked();
    expect(screen.getByRole("radio", { name: /write/i })).not.toBeChecked();
    // …and Generate is disabled until the user actively picks one (no default → nothing minted yet).
    expect(screen.getByRole("button", { name: /generate token/i })).toBeDisabled();
  });

  it("pick READ → Generate → mints a read-scoped token that appears in the snippet", async () => {
    const user = userEvent.setup();
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);
    expect(createToken).not.toHaveBeenCalled();   // still nothing before the click

    await pickScope(user, "read");
    await clickGenerate(user);

    await waitFor(() => expect(createToken).toHaveBeenCalledTimes(1));
    // name is "<client> (connect)", scope (2nd arg) is "read", brainScope + expiry null (least-privilege).
    expect(createToken.mock.calls[0][0]).toBe("Cursor (connect)");
    expect(createToken.mock.calls[0][1]).toBe("read");
    expect(createToken.mock.calls[0][2]).toBeNull();
    expect(createToken.mock.calls[0][3]).toBeNull();
    // the minted token now fills the snippet; the placeholder is gone. (It's in BOTH the config
    // <pre> and the dedicated copy row now, so match all occurrences.)
    await waitFor(() => expect(screen.getAllByText(/stoa_pat_LIVE/).length).toBeGreaterThan(0));
    expect(screen.queryByText(/<YOUR-STOA-PAT>/)).not.toBeInTheDocument();
  });

  it("pick WRITE → Generate → mints a write-scoped token", async () => {
    const user = userEvent.setup();
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    await pickScope(user, "write");
    await clickGenerate(user);

    await waitFor(() => expect(createToken).toHaveBeenCalledTimes(1));
    expect(createToken.mock.calls[0][1]).toBe("write");
    await waitFor(() => expect(screen.getAllByText(/stoa_pat_LIVE/).length).toBeGreaterThan(0));
  });

  it("scope-change invariant: switching scope after generating clears the stale-scope token from the snippet", async () => {
    const user = userEvent.setup();
    // Distinct tokens per scope so we can prove the snippet token tracks the SELECTED scope.
    createToken.mockImplementation(async (_name: string, scope: string) =>
      ({ id: scope, token: scope === "read" ? "stoa_pat_READ" : "stoa_pat_WRITE", last4: "X", scope }));

    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    await pickScope(user, "read");
    await clickGenerate(user);
    await waitFor(() => expect(screen.getAllByText(/stoa_pat_READ/).length).toBeGreaterThan(0));

    // Change the selection to write: the read token must NOT remain anywhere (a stale-scope token
    // in the snippet OR the copy row would be a real bug — the load-bearing invariant). It reverts
    // to the placeholder until the user generates again for the new scope.
    await pickScope(user, "write");
    expect(screen.queryByText(/stoa_pat_READ/)).not.toBeInTheDocument();
    expect(screen.getByText(/<YOUR-STOA-PAT>/)).toBeInTheDocument();

    // Generating under write mints + shows the write token, never the old read one.
    await clickGenerate(user);
    await waitFor(() => expect(screen.getAllByText(/stoa_pat_WRITE/).length).toBeGreaterThan(0));
    expect(screen.queryByText(/stoa_pat_READ/)).not.toBeInTheDocument();
    expect(createToken.mock.calls[createToken.mock.calls.length - 1][1]).toBe("write");
  });

  it("scope-change invariant (race): an in-flight mint for the OLD scope never lands under the NEW scope", async () => {
    const user = userEvent.setup();
    // First (read) mint is DEFERRED — we switch scope while it's still pending, then resolve it late.
    let resolveRead!: (v: { id: string; token: string; last4: string; scope: string }) => void;
    const readPending = new Promise<{ id: string; token: string; last4: string; scope: string }>(
      (res) => { resolveRead = res; });
    createToken.mockImplementation(async (_name: string, scope: string) =>
      scope === "read" ? readPending
        : { id: "w", token: "stoa_pat_WRITE", last4: "X", scope: "write" });

    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    await pickScope(user, "read");
    await clickGenerate(user);                       // read mint starts, stays pending

    await pickScope(user, "write");                  // switch scope BEFORE the read mint resolves
    resolveRead({ id: "r", token: "stoa_pat_READ", last4: "X", scope: "read" });   // now resolve it late

    // The late read token must never appear — it was invalidated by the scope switch.
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByText(/stoa_pat_READ/)).not.toBeInTheDocument();
    expect(screen.getByText(/<YOUR-STOA-PAT>/)).toBeInTheDocument();
  });

  it("an OAuth-only client shows guided steps and renders NO scope/Generate control and NEVER mints", () => {
    render(<ConnectDialog client={chatgpt} origin="https://demo.example.com" open onOpenChange={() => {}} />);
    // Guided step <li> renders (scope the match to the listitem, not the caveat echo of "Developer mode").
    const stepItems = screen.getAllByRole("listitem").filter((li) => /Developer mode/i.test(li.textContent ?? ""));
    expect(stepItems.length).toBeGreaterThan(0);
    // No token UI at all for OAuth-first clients.
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /generate token/i })).not.toBeInTheDocument();
    expect(createToken).not.toHaveBeenCalled();
  });

  it("mint failure degrades gracefully: shows the Settings → Access tokens guidance, keeps the placeholder, never throws", async () => {
    const user = userEvent.setup();
    createToken.mockRejectedValue(new Error("boom"));
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    await pickScope(user, "read");
    await clickGenerate(user);

    await screen.findByText(/Settings → Access tokens/);
    // the snippet keeps the placeholder — no broken/blank token in the config. Match the snippet's
    // `Bearer <YOUR-STOA-PAT>` (only in the config <code>, not the error copy which also mentions
    // "<YOUR-STOA-PAT>") so we prove the CONFIG still carries the placeholder.
    expect(screen.getByText(/Bearer <YOUR-STOA-PAT>/)).toBeInTheDocument();
    expect(screen.queryByText(/stoa_pat_LIVE/)).not.toBeInTheDocument();
  });

  it("switching to a different PAT client resets token state — the previous client's token never leaks", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />,
    );
    await pickScope(user, "read");
    await clickGenerate(user);
    await waitFor(() => expect(screen.getAllByText(/stoa_pat_LIVE/).length).toBeGreaterThan(0));

    // The gallery reuses the SAME dialog instance across selections (no React key), so switching
    // client is a prop change: its reset effect (keyed on client) must clear pat + scope, else the
    // previous client's live token stays on screen for a client the user only clicked to look at.
    rerender(<ConnectDialog client={windsurf} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    // The new client mints nothing (no auto-mint) and shows the placeholder — the old token is gone.
    expect(screen.queryByText(/stoa_pat_LIVE/)).not.toBeInTheDocument();
    expect(screen.getByText(/<YOUR-STOA-PAT>/)).toBeInTheDocument();
    // and the scope selection is reset (nothing pre-picked), so Generate is disabled again.
    expect(screen.getByRole("radio", { name: /read/i })).not.toBeChecked();
    expect(screen.getByRole("button", { name: /generate token/i })).toBeDisabled();
  });

  it("FIX 1: a successful mint surfaces the raw token in a dedicated copy row, distinct from the config <pre>", async () => {
    const user = userEvent.setup();
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    await pickScope(user, "read");
    await clickGenerate(user);

    // The dedicated token row exists and carries the raw token + a Copy button — one reliable copy
    // target for every install path (not buried inside the snippet).
    const row = await screen.findByTestId("minted-token-row");
    expect(within(row).getByText(/stoa_pat_LIVE/)).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: /copy/i })).toBeInTheDocument();
    // It's genuinely a distinct element from the config <pre> block (the row is not a <pre>).
    expect(row.closest("pre")).toBeNull();
    expect(within(row).queryByText(/<PRE>/i)).toBeNull();
    // The "grants access until you revoke it" note is anchored to the row.
    expect(within(row).getByText(/Settings → Access tokens/)).toBeInTheDocument();
  });

  it("FIX 2 (load-bearing): VS Code dead-end fixed — token is visible+copyable in the row even though the config renders ${input:stoa-pat}", async () => {
    const user = userEvent.setup();
    render(<ConnectDialog client={vscode} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    await pickScope(user, "read");
    await clickGenerate(user);

    // The minted PAT IS reachable — it lives in the dedicated copy row, so the user has something to
    // paste when VS Code's input prompt asks (the token is shown-once → burned).
    const row = await screen.findByTestId("minted-token-row");
    expect(within(row).getByText(/stoa_pat_LIVE/)).toBeInTheDocument();

    // The committed-config snippet still correctly uses the ${input:stoa-pat} reference, NOT the raw
    // token (the ref also appears in a caveat, so match all) — and the token appears exactly once (in
    // the row), never leaked into the .vscode/mcp.json snippet.
    expect(screen.getAllByText(/\$\{input:stoa-pat\}/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/stoa_pat_LIVE/)).toHaveLength(1);
  });

  it("FIX 3: placeholder-not-ready caption shows while usesPat && no token, and disappears after minting", async () => {
    const user = userEvent.setup();
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    // Before a token exists, the snippet is a placeholder — warn the user it isn't ready to use yet.
    expect(screen.getByText(/Generate a token above first/i)).toBeInTheDocument();

    await pickScope(user, "read");
    await clickGenerate(user);
    await screen.findByTestId("minted-token-row");

    // Once minted, the snippet is real — the warning is gone.
    expect(screen.queryByText(/Generate a token above first/i)).not.toBeInTheDocument();
  });

  it("FIX 3: an OAuth-only client (no token control) shows NO placeholder-not-ready caption — its snippet is complete", () => {
    render(<ConnectDialog client={chatgpt} origin="https://demo.example.com" open onOpenChange={() => {}} />);
    expect(screen.queryByText(/Generate a token above first/i)).not.toBeInTheDocument();
  });

  it("FIX 4: no duplicate mints — after a mint on an unchanged scope, an idle re-click does NOT mint; only an explicit Regenerate does; switching scope re-enables Generate", async () => {
    const user = userEvent.setup();
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    await pickScope(user, "read");
    await clickGenerate(user);
    await waitFor(() => expect(createToken).toHaveBeenCalledTimes(1));
    await screen.findByTestId("minted-token-row");

    // The Generate button is now disabled — an idle second click on the SAME scope mints nothing.
    const gen = screen.getByRole("button", { name: /^generate token$/i });
    expect(gen).toBeDisabled();
    await user.click(gen);
    expect(createToken).toHaveBeenCalledTimes(1);   // still 1 — no accidental duplicate

    // A deliberate Regenerate IS honored (a second mint is intentional, not an idle re-click).
    await user.click(screen.getByRole("button", { name: /regenerate/i }));
    await waitFor(() => expect(createToken).toHaveBeenCalledTimes(2));

    // Switching scope clears the token and re-enables Generate for the NEW scope (preserved behavior).
    await pickScope(user, "write");
    expect(screen.queryByTestId("minted-token-row")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^generate token$/i })).toBeEnabled();
  });

  it("FIX 4: switching scope after a mint shows a self-explanatory 'generate a new token' hint", async () => {
    const user = userEvent.setup();
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);

    await pickScope(user, "read");
    await clickGenerate(user);
    await screen.findByTestId("minted-token-row");

    await pickScope(user, "write");   // clears the read token silently → explain it
    expect(screen.getByText(/Scope changed/i)).toBeInTheDocument();
  });

  it("FIX 5: disabled Generate explains why (pick a scope), and read is marked recommended", () => {
    render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);
    // No scope picked → Generate disabled, with a reason nearby.
    expect(screen.getByRole("button", { name: /^generate token$/i })).toBeDisabled();
    expect(screen.getByText(/Pick a scope to enable/i)).toBeInTheDocument();
    // read carries a gentle least-privilege nudge (write is still fully available).
    expect(screen.getByRole("radio", { name: /recommended/i })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /^write/i })).toBeInTheDocument();
  });

  it("public-only client on a localhost origin shows the public-URL warning", () => {
    render(<ConnectDialog client={chatgpt} origin="http://localhost:5173" open onOpenChange={() => {}} />);
    expect(screen.getAllByText(/public/i).length).toBeGreaterThan(0);
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  it("warns for a public-only client on an RFC-1918 172.16/12 private origin", () => {
    // Guards the isPrivateOrigin 172.(16-31) branch — a common Docker/corp-VPN range.
    render(<ConnectDialog client={chatgpt} origin="http://172.20.0.5:8000" open onOpenChange={() => {}} />);
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getAllByText(/public/i).length).toBeGreaterThan(0);
  });

  it("public-only client on a private origin: ui-steps show the public-host PLACEHOLDER, not the dead localhost URL", () => {
    // A cloud-only client (ChatGPT) connects from the vendor's cloud, so a live localhost /mcp URL
    // can NEVER work for it — showing it is misleading. The ui-steps must show the SHAPE they'll need
    // once stoa is public, not a copy of the unreachable localhost origin.
    render(<ConnectDialog client={chatgpt} origin="http://localhost:5173" open onOpenChange={() => {}} />);
    // The dead localhost endpoint must NOT appear anywhere (its only render site was the ui-steps URL).
    expect(screen.queryByText(/localhost:5173\/mcp/)).not.toBeInTheDocument();
    // Instead, the public-host placeholder communicates the shape they'll need.
    expect(screen.getByText(/https:\/\/<your-public-stoa-host>\/mcp/)).toBeInTheDocument();
    // The "needs a public URL" warning still shows.
    expect(screen.getByRole("alert")).toBeInTheDocument();
  });

  it("public-only client on a PUBLIC origin: ui-steps show the REAL url (no placeholder, no warning)", () => {
    render(<ConnectDialog client={chatgpt} origin="https://demo.example.com" open onOpenChange={() => {}} />);
    // A reachable public origin → the real endpoint is shown as today.
    expect(screen.getByText(/demo\.example\.com\/mcp/)).toBeInTheDocument();
    // …and neither the placeholder nor the warning appears.
    expect(screen.queryByText(/<your-public-stoa-host>/)).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  // Kiro's ONE-CLICK "Add to Kiro" link is minted by kiro.dev's remote launch service, which WAF-403s
  // any config whose url host is loopback/private/bare-IP (SSRF guard). So for a local stoa we must NOT
  // show a button that kiro.dev will refuse — suppress it and point at the manual .kiro config (which
  // works fine, Kiro being a local IDE that reaches localhost directly). This is the load-bearing regression.
  it("Kiro one-click is SUPPRESSED on a private origin — note shown, manual .kiro config still renders", () => {
    render(<ConnectDialog client={kiro} origin="http://localhost:5173" open onOpenChange={() => {}} />);
    // No "Add to Kiro" button/link — it would 403 for a localhost config.
    expect(screen.queryByRole("link", { name: /add to kiro/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /add to kiro/i })).not.toBeInTheDocument();
    // The explanatory note IS present, pointing at the manual config for a local stoa.
    expect(screen.getByText(/one-click install is only available when stoa is on a public URL/i)).toBeInTheDocument();
    // The manual .kiro/settings/mcp.json config block STILL renders (Kiro reaches localhost fine).
    // (`.kiro/settings/mcp.json` also appears in the note + a caveat, so match all occurrences.)
    expect(screen.getAllByText(/\.kiro\/settings\/mcp\.json/).length).toBeGreaterThan(0);
    // The config <pre> carries the real localhost endpoint — proof the manual config is intact.
    expect(screen.getByText(/localhost:5173\/mcp/)).toBeInTheDocument();
  });

  it("Kiro one-click is SHOWN on a public origin — the kiro.dev launch link renders", () => {
    render(<ConnectDialog client={kiro} origin="https://demo.example.com" open onOpenChange={() => {}} />);
    const link = screen.getByRole("link", { name: /add to kiro/i });
    expect(link).toHaveAttribute("href", expect.stringMatching(/^https:\/\/kiro\.dev\/launch\/mcp\/add\?/));
    // and no suppression note in this case.
    expect(screen.queryByText(/one-click install is only available when stoa is on a public URL/i)).not.toBeInTheDocument();
  });

  it("non-kiro deeplink (Cursor) is UNAFFECTED on a private origin — its cursor:// button still renders", () => {
    // Cursor's cursor:// is a client-side scheme, NOT subject to kiro.dev's WAF check — guard against over-suppressing.
    render(<ConnectDialog client={cursor} origin="http://localhost:5173" open onOpenChange={() => {}} />);
    const link = screen.getByRole("link", { name: /add to cursor/i });
    expect(link).toHaveAttribute("href", expect.stringMatching(/^cursor:\/\//));
    // no Kiro-style suppression note leaks onto a non-kiro client.
    expect(screen.queryByText(/one-click install is only available when stoa is on a public URL/i)).not.toBeInTheDocument();
  });

  // FIX 2 (no-auth / none mode): when the stoa runs without auth, POST /api/auth/tokens 400s
  // ("identity not persisted"), so a "Generate token" control is a dead button. When authEnabled is
  // false we must HIDE minting, explain it, and render a tokenless config (a none-mode /mcp accepts
  // the local owner without a bearer).
  describe("FIX 2: no-auth (none) mode — no dead Generate control, tokenless config", () => {
    it("a PAT client with authEnabled={false} shows the no-auth note, NO token control, and mints nothing", () => {
      render(<ConnectDialog client={cursor} origin="http://localhost:5173" open onOpenChange={() => {}} authEnabled={false} />);
      // No scope radios, no Generate button — the dead-mint control is gone.
      expect(screen.queryByRole("radio")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /generate token/i })).not.toBeInTheDocument();
      // The explanatory no-auth note is present.
      expect(screen.getByText(/without authentication/i)).toBeInTheDocument();
      expect(screen.getByText(/no token needed/i)).toBeInTheDocument();
      // Nothing is minted (there's nothing to mint against).
      expect(createToken).not.toHaveBeenCalled();
    });

    it("a PAT client with authEnabled={false} renders a TOKENLESS config — no Bearer, no <YOUR-STOA-PAT>, real endpoint present", () => {
      render(<ConnectDialog client={cursor} origin="http://localhost:5173" open onOpenChange={() => {}} authEnabled={false} />);
      // The config the user copies works for a none-mode local stoa: it carries the real endpoint…
      expect(screen.getByText(/localhost:5173\/mcp/)).toBeInTheDocument();
      // …and NO bearer/token placeholder (there is no token to paste, and none is needed).
      expect(screen.queryByText(/Bearer/)).not.toBeInTheDocument();
      expect(screen.queryByText(/<YOUR-STOA-PAT>/)).not.toBeInTheDocument();
      // …and no "generate a token above first" dead-placeholder caption.
      expect(screen.queryByText(/Generate a token above first/i)).not.toBeInTheDocument();
    });

    it("authEnabled defaults to true — the token control still shows when the prop is omitted (existing behavior preserved)", () => {
      render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} />);
      expect(screen.getByRole("button", { name: /generate token/i })).toBeInTheDocument();
      expect(screen.getByText(/<YOUR-STOA-PAT>/)).toBeInTheDocument();
      expect(screen.queryByText(/without authentication/i)).not.toBeInTheDocument();
    });

    it("explicit authEnabled={true} keeps the token control (the security invariant path is untouched by the flag)", () => {
      render(<ConnectDialog client={cursor} origin="https://demo.example.com" open onOpenChange={() => {}} authEnabled={true} />);
      expect(screen.getByRole("button", { name: /generate token/i })).toBeInTheDocument();
    });
  });
});
