import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { Loader2, ShieldQuestion } from "lucide-react";
import { Button } from "@/components/ui/button";
import { getConsent, decideConsent, type ConsentDetails } from "@/api/client";

// OAuth authorization-server consent screen. A DCR client (ChatGPT, Claude.ai, a local
// agent) sends the user here to approve access to their stoa brains; on a decision we POST it and
// navigate to the client's callback URL the server returns.
//
// Confused-deputy defense (load-bearing): `client_name` and `redirect_host` are CLIENT-CONTROLLED
// (a self-asserted DCR client can put anything there). They are rendered ONLY as React text —
// never dangerouslySetInnerHTML, never interpolated into an href — so a hostile label can't inject
// markup or spoof a trusted origin. The redirect host is shown prominently because it's the
// trustworthy "where will you be sent back to" signal; the name is just a label.
export function ConsentView() {
  const { rid = "" } = useParams();
  const [details, setDetails] = useState<ConsentDetails | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getConsent(rid)
      .then(setDetails)
      .catch(() => setError("This authorization request has expired. Please start again from your app."));
  }, [rid]);

  async function decide(approve: boolean) {
    setBusy(true);
    setError(null);
    try {
      const { redirect_to } = await decideConsent(rid, approve);
      window.location.assign(redirect_to);
    } catch {
      // Terminal on purpose — NOT an in-place retry. A failed POST may have already consumed the
      // authorization code server-side, so re-submitting here could complete a half-finished grant
      // or double-spend the code. The correct recovery is starting a fresh /authorize from the app
      // (which mints a new code). setBusy(false) below is just tidy state-reset, not a retry enabler.
      setError("Something went wrong completing authorization. Please try again from your app.");
      setBusy(false);
    }
  }

  if (error) {
    return (
      <div className="mx-auto max-w-md p-8 text-center text-sm text-muted-foreground">{error}</div>
    );
  }
  if (!details) {
    return (
      <div className="mx-auto max-w-md p-8 text-center text-sm text-muted-foreground">
        <Loader2 className="mx-auto size-5 animate-spin" aria-hidden /> Loading…
      </div>
    );
  }

  return (
    <div className="mx-auto mt-[8vh] max-w-md">
      <div className="edge-highlight rounded-[var(--radius)] border border-border bg-card p-8 shadow-md">
      <div className="flex items-center gap-2">
        <ShieldQuestion className="size-5 text-secondary-brand" aria-hidden />
        <h1 className="font-display text-xl">Allow access?</h1>
      </div>
      <p className="mt-3 text-sm">
        {/* client_name is client-controlled — rendered as inert text via React escaping. Fall back
            to a placeholder so an empty self-asserted name doesn't render a blank label. */}
        <span className="font-medium">{details.client_name || "(unnamed app)"}</span> is requesting access to your stoa brains.
      </p>
      <ul className="mt-4 space-y-2 text-sm text-muted-foreground">
        <li>{details.scope_human}</li>
        <li>
          Will return you to{" "}
          {/* redirect_host is the trustworthy signal — shown prominently, still inert text. */}
          <span className="font-mono text-foreground">{details.redirect_host}</span>
        </li>
        {details.loopback && (
          <li className="text-warn">
            This app runs locally on your machine — only continue if you started it.
          </li>
        )}
      </ul>
      <div className="mt-6 flex gap-3">
        <Button type="button" disabled={busy} onClick={() => void decide(true)}>
          {busy && <Loader2 className="size-4 animate-spin" aria-hidden />} Allow
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={() => void decide(false)}>
          Deny
        </Button>
      </div>
      </div>
    </div>
  );
}
