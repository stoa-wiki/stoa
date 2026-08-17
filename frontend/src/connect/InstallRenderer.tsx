import { useCallback, useRef, useState } from "react";
import { Check, Copy, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { createToken } from "../api/auth";
import { renderConfigFile, renderCliCommand, renderDeeplink } from "./render";
import type { InstallMethod } from "./types";

// Shared "install renderer" — the ONE place the /connect surfaces render an install flow, so
// the classic per-client dialog (ConnectDialog) and the new guided wizard (ConnectWizard) share
// identical rendering + token logic instead of duplicating it. Extracted verbatim from the original
// ConnectDialog body; the security invariants it enforces are unchanged:
//   • nothing is minted until the user explicitly clicks Generate (no mint-on-open),
//   • a token NEVER enters a deeplink URL (renderDeeplink is tokenless),
//   • the snippet's token always matches the currently-selected scope (switching scope clears it),
//   • OAuth-first clients render no token control and mint nothing (guided browser consent instead).

export type Scope = "read" | "write";

export function CopyButton({ value }: { value: string }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      type="button" variant="secondary" size="sm"
      onClick={async () => {
        // navigator.clipboard is unavailable on non-secure origins / old browsers — degrade
        // gracefully to no-op rather than throwing.
        try { await navigator.clipboard.writeText(value); setDone(true); setTimeout(() => setDone(false), 1500); }
        catch { setDone(false); }
      }}
    >
      {done ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
      {done ? "Copied" : "Copy"}
    </Button>
  );
}

// A client is "public-only" reachable ⇒ it connects from the vendor's cloud, so a local/private
// stoa origin can't be reached. Match localhost, IPv4/IPv6 loopback, and the RFC-1918 private
// ranges in full: 10.0.0.0/8, 172.16.0.0/12 (172.16–172.31), and 192.168.0.0/16.
export function isPrivateOrigin(origin: string): boolean {
  return /^https?:\/\/(localhost|127\.|0\.0\.0\.0|\[::1\]|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(origin);
}

export function Block({ label, code, placeholder }: { label: string; code: string; placeholder?: boolean }) {
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate text-[11px] font-medium text-muted-foreground">{label}</span>
        <CopyButton value={code} />
      </div>
      {/* whole snippet is the text of ONE <code> so a substring match finds the token + origin */}
      <pre className="overflow-x-auto rounded bg-muted p-2 text-xs"><code>{code}</code></pre>
      {/* Copy stays enabled (a user may want the shape) but we flag that it's not yet usable — a
          minted token has to replace the <YOUR-STOA-PAT> placeholder first. */}
      {placeholder && (
        <p className="text-[11px] text-muted-foreground">
          ⚠ Generate a token above first — this shows a placeholder until you do.
        </p>
      )}
    </div>
  );
}

// The no-auth note: shown in place of the TokenControl when this stoa runs WITHOUT auth
// (STOA_AUTH_MODE=none — the local docker default). There, POST /api/auth/tokens 400s ("identity
// not persisted"), so a "Generate token" button would be a dead control. A none-mode /mcp resolves
// the implicit local owner with NO bearer, so the config we render alongside is tokenless — this
// note explains why there's no token step and that the shown config already works as-is.
export function NoAuthNote() {
  return (
    <div className="space-y-1 rounded-md border border-dashed p-3 text-[11px] text-muted-foreground">
      <p>
        This stoa runs <strong>without authentication</strong> (local / <code>none</code> mode) —
        no token needed. Local clients connect to the endpoint directly; the config below uses no token.
      </p>
      <p>
        To mint scoped tokens, enable auth via <code>STOA_AUTH_MODE</code>.
      </p>
    </div>
  );
}

// The token strip: pick read/write (no default), then Generate mints on demand. Kept
// intentionally light — native radios + a button = accessible and
// dependency-free; the two labels are copy-clear about what each scope grants.
//
// After a successful mint the raw token is surfaced in a DEDICATED copy row (the load-bearing UX
// fix): the token is shown-once → burned, and for some clients (VS Code's `${input:stoa-pat}`, the
// deeplink "paste when asked" flow) it appears NOWHERE else copyable, so this row is the single
// reliable copy target for every install path. Generate disables once a token exists for the
// selected scope (a separate, deliberate "Regenerate" is required for a second mint) so an idle
// re-click can't mint duplicate live PATs. Switching scope clears the token + re-enables Generate.
export function TokenControl({
  scope, minting, err, pat, scopeChanged, onPickScope, onGenerate,
}: {
  scope: Scope | null; minting: boolean; err: string | null; pat: string | null; scopeChanged: boolean;
  onPickScope: (s: Scope) => void; onGenerate: () => void;
}) {
  const minted = pat !== null;
  return (
    <div className="space-y-2 rounded-md border p-3">
      <p className="text-xs font-medium">Generate an access token</p>
      <fieldset className="space-y-1" aria-label="Token scope">
        <label className="flex cursor-pointer items-start gap-2 text-xs">
          <input
            type="radio" name="stoa-token-scope" value="read" className="mt-0.5"
            checked={scope === "read"} onChange={() => onPickScope("read")}
          />
          {/* read is the least-privilege default — gently marked recommended without hiding write */}
          <span><strong>read</strong> — ask &amp; look up (can’t add documents){" "}
            <span className="text-muted-foreground">· recommended for most connections</span></span>
        </label>
        <label className="flex cursor-pointer items-start gap-2 text-xs">
          <input
            type="radio" name="stoa-token-scope" value="write" className="mt-0.5"
            checked={scope === "write"} onChange={() => onPickScope("write")}
          />
          <span><strong>write</strong> — also add documents to your brain</span>
        </label>
      </fieldset>
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" size="sm" disabled={scope === null || minting || minted} onClick={onGenerate}>
            {minting && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            Generate token
          </Button>
          {/* a second mint must be deliberate — never an idle re-click on an unchanged scope */}
          {minted && (
            <Button type="button" variant="ghost" size="sm" disabled={minting} onClick={onGenerate}>
              Regenerate
            </Button>
          )}
          {/* microcopy: say WHY the button is greyed instead of leaving a dead control */}
          {scope === null && (
            <span className="text-[11px] text-muted-foreground">Pick a scope to enable</span>
          )}
        </div>
        {/* scope-switch is otherwise silent (snippet reverts to placeholder) — make it self-explanatory */}
        {scopeChanged && !minting && !minted && scope !== null && (
          <p className="text-[11px] text-muted-foreground">
            Scope changed — generate a new token to fill the config.
          </p>
        )}
      </div>

      {/* The dedicated copy row: the ONE reliable place to grab the shown-once token, for every
          install path (config text / deeplink-prompt / VS Code input prompt / ui-steps). */}
      {pat && scope && (
        <div data-testid="minted-token-row" className="space-y-1 rounded-md border border-dashed p-2">
          <p className="text-[11px] font-medium">Your token — copy it now (shown once):</p>
          <div className="flex items-center gap-2">
            <code className="min-w-0 flex-1 overflow-x-auto rounded bg-muted px-2 py-1 text-xs">{pat}</code>
            <CopyButton value={pat} />
          </div>
          <p className="text-[11px] text-muted-foreground">
            This <strong>{scope === "read" ? "read-only" : "read + write"}</strong> token grants access
            to your brains until you revoke it (Settings → Access tokens).
          </p>
        </div>
      )}

      {/* role=alert so assistive tech announces a dynamic mint failure when it appears */}
      {err && <p role="alert" className="text-[11px] text-destructive">{err}</p>}
    </div>
  );
}

// The stateful token machine, extracted so both the dialog and the wizard's result card drive the
// SAME logic. Returns everything TokenControl needs plus `effectivePat` (the raw token or the
// <YOUR-STOA-PAT> placeholder) and a `reset()` the caller fires when the client/dialog identity
// changes. The monotonic `gen` ref is the load-bearing correctness guard: a mint's result is applied
// only if its generation still matches — so a late-resolving mint for an OLD scope can never land a
// stale-scope token, and no state is set after the owner resets/unmounts.
export function useTokenControl(clientName: string) {
  const [scope, setScope] = useState<Scope | null>(null);
  const [pat, setPat] = useState<string | null>(null);
  const [minting, setMinting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // True once the user has switched scope away from a minted token (clearing it): lets us explain
  // the snippet-reverts-to-placeholder moment instead of leaving a silent "did it break?" gap.
  const [scopeChanged, setScopeChanged] = useState(false);
  const gen = useRef(0);

  // Reset ALL token state (bumping the generation invalidates any in-flight mint). Stable identity so
  // callers can safely list it in an effect's deps.
  const reset = useCallback(() => {
    gen.current += 1;
    setScope(null); setPat(null); setMinting(false); setErr(null); setScopeChanged(false);
  }, []);

  function pickScope(s: Scope) {
    if (s === scope) return;
    // Selecting a new scope invalidates any current token (it belonged to the old scope) and any
    // in-flight mint — the snippet reverts to the placeholder until the user generates for THIS scope.
    gen.current += 1;
    // If a token (or an in-flight mint) existed for the old scope, flag the switch so we can explain
    // the now-cleared snippet; a fresh pick with nothing minted yet needs no "scope changed" note.
    if (pat !== null || minting) setScopeChanged(true);
    setScope(s);
    setPat(null); setErr(null); setMinting(false);
  }

  function generate() {
    if (!scope || minting) return;
    setScopeChanged(false);   // an explicit (re)generate resolves the "scope changed" prompt
    gen.current += 1;
    const id = gen.current;            // this mint is valid only while the generation is unchanged…
    setMinting(true); setErr(null); setPat(null);
    createToken(`${clientName} (connect)`, scope, null, null)
      .then((r) => { if (gen.current === id) setPat(r.token); })
      .catch(() => { if (gen.current === id) setErr("Couldn’t mint a token — create one in Settings → Access tokens and paste it in where the snippet shows <YOUR-STOA-PAT>."); })
      .finally(() => { if (gen.current === id) setMinting(false); });
  }

  const effectivePat = pat ?? "<YOUR-STOA-PAT>";
  return { scope, pat, minting, err, scopeChanged, effectivePat, pickScope, generate, reset };
}

// Render a set of install methods (config-file / cli-command / deeplink / ui-steps) for a client +
// origin. Extracted verbatim from ConnectDialog's `client.install.map(...)` body — including the two
// localhost guards it grew: (1) Kiro's one-click deeplink is SUPPRESSED on a private origin (kiro.dev's
// remote launch service WAF-403s a localhost config) in favor of the manual config, and (2) a
// public-only client's ui-steps show a public-host PLACEHOLDER on a private origin instead of the dead
// localhost /mcp URL. `usesPat` drives the "placeholder not ready" caption on token-bearing snippets;
// `pat` is the raw minted token (null ⇒ show <YOUR-STOA-PAT>).
export function InstallMethods({
  methods, clientName, url, pat, usesPat, warnPublic, origin, tokenless = false,
}: {
  methods: InstallMethod[]; clientName: string; url: string;
  pat: string | null; usesPat: boolean; warnPublic: boolean; origin: string;
  // tokenless: the target stoa runs without auth (none mode) → render configs/commands with
  // NO Authorization header (a none-mode /mcp accepts the implicit owner), and no "placeholder not
  // ready" caption (there's no token to fill in).
  tokenless?: boolean;
}) {
  const effectivePat = pat ?? "<YOUR-STOA-PAT>";
  return (
    <div className="space-y-4">
      {methods.map((inst, i) => {
        // A PAT-using snippet still shows the <YOUR-STOA-PAT> placeholder until a token is
        // minted — flag it so a user doesn't copy an incomplete snippet thinking it's ready.
        // (OAuth-only clients have no token control; their snippets are complete as-is.) When
        // tokenless, the snippet carries no token at all, so it's never a waiting placeholder.
        const placeholder = usesPat && pat === null && !tokenless;
        if (inst.kind === "cli-command") {
          const cmd = renderCliCommand(inst.template, { url, pat: effectivePat }, { tokenless });
          return <Block key={i} label="Run this" code={cmd} placeholder={placeholder} />;
        }
        if (inst.kind === "config-file") {
          const cfg = renderConfigFile(inst, { name: "stoa", url, pat: effectivePat }, { tokenless });
          // VS Code's committed config uses ${input:stoa-pat}, not the raw PAT — its snippet is
          // never a "placeholder waiting for a token", so don't flag it as incomplete.
          return <Block key={i} label={inst.path} code={cfg} placeholder={placeholder && !inst.secretInput} />;
        }
        if (inst.kind === "deeplink") {
          // Kiro's one-click link is minted by kiro.dev's REMOTE launch service, which WAF-403s any
          // config whose url host is loopback/private/bare-IP (an SSRF guard). A local stoa would
          // hand it a localhost url → the button just 403s (looks broken, isn't). So for a private
          // origin, suppress the button and point at the manual .kiro config below — which works
          // fine, Kiro being a local IDE that reaches localhost directly. Only Kiro's deeplink is
          // affected: Cursor's `cursor://` / VS Code's redirect are client-side schemes kiro.dev
          // never sees, so they're unchanged regardless of origin.
          const kiroBlockedLocally = inst.scheme === "kiro" && isPrivateOrigin(origin);
          if (kiroBlockedLocally) {
            return (
              <p key={i} className="text-[11px] text-muted-foreground">
                Kiro’s one-click install is only available when stoa is on a public URL (its launch
                service can’t accept a localhost/private address). Use the{" "}
                <code className="rounded bg-muted px-1 py-0.5">.kiro/settings/mcp.json</code> config
                below — it works with a local stoa.
              </p>
            );
          }
          const link = renderDeeplink(inst, { name: "stoa", url });
          return (
            <div key={i} className="space-y-1">
              <a href={link} className="inline-flex"><Button size="sm">Add to {clientName}</Button></a>
              <p className="text-[11px] text-muted-foreground">
                Opens {clientName} pre-filled. Paste your token when the client asks — it’s never
                placed in the link.
              </p>
            </div>
          );
        }
        // ui-steps
        return (
          <ol key={i} className="list-decimal space-y-1 pl-5 text-sm">
            {inst.steps.map((s, j) => <li key={j}>{s}</li>)}
            {/* A public-only client viewed from a private/localhost stoa (warnPublic) can NEVER
                reach the live localhost URL — it connects from the vendor's cloud. Showing the
                dead `http://localhost/mcp` is misleading, so show the SHAPE they'll need once
                stoa is public (static placeholder, no copy button — copying localhost is a trap).
                A public origin (or a reachability:"any" client) still gets the real url + Copy. */}
            {warnPublic ? (
              <li className="flex flex-wrap items-center gap-2">
                stoa MCP URL:
                <code className="rounded bg-muted px-2 py-0.5 text-xs">https://&lt;your-public-stoa-host&gt;/mcp</code>
                <span className="text-[11px] text-muted-foreground">(once your stoa is public)</span>
              </li>
            ) : (
              <li className="flex flex-wrap items-center gap-2">
                stoa MCP URL:
                <code className="rounded bg-muted px-2 py-0.5 text-xs">{url}</code>
                <CopyButton value={url} />
              </li>
            )}
          </ol>
        );
      })}
    </div>
  );
}
