import { useEffect, useState } from "react";
import { Loader2, Plug } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { disconnectApp, listConnectedApps, type ConnectedApp } from "@/api/client";

// Connected Apps: the OAuth authorization-server counterpart to TokensPanel. Lists the DCR
// clients (ChatGPT, Claude.ai, a local agent) the user granted access to over the OAuth flow, and
// lets them disconnect one behind a confirm. `client_name` is CLIENT-CONTROLLED (self-asserted at
// registration), so it's rendered as inert text via React escaping — never as HTML.

function AppItem({ app, onChanged }: { app: ConnectedApp; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const disconnect = async () => {
    setBusy(true); setErr(null);
    try {
      await disconnectApp(app.client_id);
      setConfirmOpen(false);
      onChanged();
    } catch {
      setErr("Couldn’t disconnect. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const granted = app.granted_at ? new Date(app.granted_at).toLocaleDateString() : "";

  return (
    <li className="rounded-lg border border-border/60 p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0 truncate text-sm">
          <span className="font-medium">{app.client_name || "(unnamed app)"}</span>
          <span className="text-muted-foreground"> · {app.scope}</span>
          {granted && <span className="text-muted-foreground"> · {granted}</span>}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <Button type="button" variant="ghost" size="sm" className="text-destructive"
                  onClick={() => setConfirmOpen(true)}>
            Disconnect
          </Button>
        </div>
      </div>
      {err && <p className="mt-1 text-xs text-destructive">{err}</p>}

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Disconnect this app?</DialogTitle>
            <DialogDescription>
              “{app.client_name || "(unnamed app)"}” will lose access to your brains immediately. It
              must ask for access again before it can connect. This can’t be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirmOpen(false)}>Cancel</Button>
            <Button variant="destructive" disabled={busy} onClick={() => void disconnect()}>
              {busy && <Loader2 className="size-4 animate-spin" aria-hidden />} Disconnect
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </li>
  );
}

export function ConnectedAppsPanel() {
  const [apps, setApps] = useState<ConnectedApp[]>([]);

  const refresh = () => listConnectedApps().then(setApps).catch(() => setApps([]));
  useEffect(() => { refresh(); }, []);

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <Plug className="size-4" aria-hidden />
        <h4 className="font-medium">Connected apps</h4>
      </div>
      <p className="text-xs text-muted-foreground">
        Apps you’ve allowed to reach your brains through sign-in (e.g. ChatGPT, Claude.ai).
        Disconnect any you no longer use.
      </p>

      {apps.length === 0 ? (
        <p className="text-xs text-muted-foreground">No connected apps yet.</p>
      ) : (
        <ul className="space-y-2">
          {apps.map((a) => <AppItem key={a.client_id} app={a} onChanged={refresh} />)}
        </ul>
      )}
    </div>
  );
}
