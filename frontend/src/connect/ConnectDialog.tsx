import { useEffect } from "react";
import { Globe, KeyRound } from "lucide-react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { InstallMethods, NoAuthNote, TokenControl, isPrivateOrigin, useTokenControl } from "./InstallRenderer";
import { ClientLogo } from "./ClientLogos";
import { ToolSurface, WriteSafetyNote } from "./ConnectBits";
import { caveatText, isDocOnly, type ClientEntry } from "./types";

// The per-client install flow. Opened from the /connect gallery ("All clients" tab): fills the
// real endpoint (window.location.origin + /mcp) into the exact config/command/deeplink that client
// wants. For a token-first client the user PICKS a scope (read/write) and mints a PAT ON DEMAND —
// nothing is minted on open. The rendering + token machine now live in the shared InstallRenderer so
// the guided wizard (ConnectWizard) reuses the exact same logic; this dialog is a thin shell over it
// (dialog chrome + the "show every install method for this client" All-clients-tab behavior). The
// security invariants (nothing minted until Generate; token never in a deeplink URL; snippet token
// matches scope; OAuth clients mint nothing) are enforced in InstallRenderer, unchanged.

export function ConnectDialog({ client, origin, open, onOpenChange, authEnabled = true }: {
  client: ClientEntry; origin: string; open: boolean; onOpenChange: (o: boolean) => void;
  // authEnabled: does this stoa run WITH auth? Defaults true (auth ON is the safe assumption).
  // When false (STOA_AUTH_MODE=none), a PAT client can't mint (the endpoint 400s), so we hide the
  // token control, show the no-auth note, and render a tokenless config that works for the none-mode
  // local owner. OAuth clients are unaffected (they mint nothing regardless).
  authEnabled?: boolean;
}) {
  const url = `${origin}/mcp`;
  // A PAT client normally shows the token control. When auth is OFF we can't mint, so the control is
  // suppressed and the config is rendered tokenless instead.
  const isPatClient = client.authMethods[0] === "pat";
  const tokenless = isPatClient && !authEnabled;
  const usesPat = isPatClient && authEnabled;
  const tc = useTokenControl(client.name);

  // Reset ALL token state when the dialog closes or the client changes (the gallery reuses one
  // dialog instance with no React key, so switching client is a prop change — without this, client
  // A's token/scope would show for client B). tc.reset bumps the mint generation (invalidating any
  // in-flight mint) and clears scope/pat/error.
  useEffect(() => { tc.reset(); }, [client, open, tc.reset]);

  const warnPublic = client.reachability === "public-only" && isPrivateOrigin(origin);

  const isOAuth = client.authMethods[0] === "oauth";
  // Numbered steps ("1 · Generate…", "2 · Add to your config"): the token
  // step is 1 when shown, the config/steps block the next number (or 1 when there's no token step).
  let stepNo = 1;
  const isCmd = client.category === "cli";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] max-w-lg overflow-y-auto">
        {/* Dialog header: the client's real logo in a tile well + a serif "Connect <name>"
            title + a small auth meta line. */}
        <DialogHeader>
          <div className="flex items-center gap-3">
            <span className="grid size-11 shrink-0 place-items-center rounded-xl border border-border bg-secondary">
              <ClientLogo id={client.id} size={24} />
            </span>
            <div className="min-w-0">
              <DialogTitle className="font-display text-[20px]">Connect {client.name}</DialogTitle>
              <div className="flex items-center gap-1.5 text-[12.5px] text-muted-foreground">
                {isOAuth
                  ? <><Globe className="size-3" aria-hidden /> Browser sign-in</>
                  : <><KeyRound className="size-3" aria-hidden /> Access token</>}
              </div>
            </div>
          </div>
        </DialogHeader>

        {warnPublic && (
          <Alert>
            <AlertTitle>This client needs a public URL</AlertTitle>
            <AlertDescription>
              {client.name} connects from the vendor’s cloud, so it can’t reach a stoa running on
              your machine. Deploy stoa to a public HTTPS URL (or use a tunnel) before connecting.
            </AlertDescription>
          </Alert>
        )}

        {/* Auth OFF (none mode): a token can't be minted → show the no-auth note in place of the
            dead Generate control. Auth ON: the normal PAT control (unchanged security invariants). */}
        {tokenless && <NoAuthNote />}
        {usesPat && (
          <div className="space-y-2">
            <div className="key-label">{stepNo++} · Generate an access token</div>
            <TokenControl
              scope={tc.scope} minting={tc.minting} err={tc.err} pat={tc.pat} scopeChanged={tc.scopeChanged}
              onPickScope={tc.pickScope} onGenerate={tc.generate}
            />
          </div>
        )}

        <div className="space-y-2">
          <div className="key-label">
            {usesPat ? `${stepNo++} · ` : ""}
            {isCmd ? "Run this" : isOAuth ? "Add stoa as a connector" : "Add to your config"}
          </div>
          <InstallMethods
            methods={client.install} clientName={client.name} url={url}
            pat={tc.pat} usesPat={usesPat} warnPublic={warnPublic} origin={origin} tokenless={tokenless}
          />
        </div>

        {/* The read-only-by-default promise (compact, same as the wizard result card). */}
        <WriteSafetyNote clientName={client.name} />

        {/* Same in-app filter as the wizard: `docOnly` caveats are for the static docs (they point the
            reader at "the in-app gallery" — which is exactly where this dialog lives), so exclude them. */}
        {(() => {
          const shown = client.caveats.filter((c) => !isDocOnly(c));
          return shown.length > 0 ? (
            <ul className="mt-1 space-y-1 text-[11px] text-muted-foreground">
              {shown.map((c, i) => <li key={i}>• {caveatText(c)}</li>)}
            </ul>
          ) : null;
        })()}

        {/* What this client can do — the 5-tool MCP surface. */}
        <div className="space-y-2.5 border-t border-border pt-3">
          <div className="key-label">What {client.name} can do with stoa</div>
          <ToolSurface />
        </div>
      </DialogContent>
    </Dialog>
  );
}
