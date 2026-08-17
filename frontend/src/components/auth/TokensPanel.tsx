import { useEffect, useState } from "react";
import { Check, Copy, KeyRound, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { createToken, listTokens, renameToken, revokeToken, type TokenRow } from "../../api/auth";
import { listBrains } from "../../api/client";
import type { Brain } from "../../api/types";

// The polished MCP / CLI access-token panel. Mint (scope · brain-scope · expiry), reveal the
// raw token ONCE with copy-to-clipboard, list, rename inline, revoke behind a confirm — plus a
// tasteful "connect a client" block. Deep per-client setup docs live in the quickstarts, not here.

function CopyButton({ value }: { value: string }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      type="button" variant="secondary" size="sm"
      onClick={async () => {
        // navigator.clipboard is unavailable on non-secure origins / old browsers — degrade
        // gracefully to a select-and-manual-copy hint rather than throwing.
        try {
          await navigator.clipboard.writeText(value);
          setDone(true);
          setTimeout(() => setDone(false), 1500);
        } catch {
          setDone(false);
        }
      }}
    >
      {done ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
      {done ? "Copied" : "Copy"}
    </Button>
  );
}

// One row in the token list: shows name / last4 / scope / created, with inline rename + revoke.
function TokenItem({ token, onChanged }: { token: TokenRow; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(token.name);
  const [busy, setBusy] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const save = async () => {
    setBusy(true); setErr(null);
    try {
      await renameToken(token.id, draft.trim() || token.name);
      setEditing(false);
      onChanged();
    } catch {
      setErr("Couldn’t rename. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const revoke = async () => {
    setBusy(true); setErr(null);
    try {
      await revokeToken(token.id);
      setConfirmOpen(false);
      onChanged();
    } catch {
      setErr("Couldn’t revoke. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const created = token.created_at ? new Date(token.created_at).toLocaleDateString() : "";

  return (
    <li className="rounded-lg border border-border/60 p-3">
      {editing ? (
        <div className="flex items-center gap-2">
          <Input
            aria-label="token name" value={draft} autoFocus
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") void save(); if (e.key === "Escape") setEditing(false); }}
          />
          <Button type="button" size="sm" disabled={busy} onClick={() => void save()}>
            {busy && <Loader2 className="size-3.5 animate-spin" aria-hidden />} Save
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => { setEditing(false); setDraft(token.name); }}>
            Cancel
          </Button>
        </div>
      ) : (
        <div className="flex items-center justify-between gap-2">
          <div className="min-w-0 truncate text-sm">
            <span className="font-medium">{token.name || "(unnamed)"}</span>
            <span className="text-muted-foreground"> · …{token.last4} · {token.scope}</span>
            {created && <span className="text-muted-foreground"> · {created}</span>}
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <Button type="button" variant="ghost" size="sm" onClick={() => { setDraft(token.name); setEditing(true); }}>
              Rename
            </Button>
            <Button type="button" variant="ghost" size="sm" className="text-destructive"
                    onClick={() => setConfirmOpen(true)}>
              Revoke
            </Button>
          </div>
        </div>
      )}
      {err && <p className="mt-1 text-xs text-destructive">{err}</p>}

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Revoke this token?</DialogTitle>
            <DialogDescription>
              “{token.name || "(unnamed)"}” (…{token.last4}) will stop working immediately. Any client
              using it must be given a new token. This can’t be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirmOpen(false)}>Cancel</Button>
            <Button variant="destructive" disabled={busy} onClick={() => void revoke()}>
              {busy && <Loader2 className="size-4 animate-spin" aria-hidden />} Revoke
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </li>
  );
}

// The "connect a client" guidance: minimal, copyable. Remote endpoint is derived from the live
// origin so it’s correct on any deploy (localhost, CloudFront, self-host) without configuration.
function ConnectGuidance() {
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const remote = `${origin}/mcp`;
  return (
    <div className="space-y-3 rounded-lg border border-border/60 p-3">
      <div className="text-[10px] uppercase tracking-wide text-muted-foreground">Connect a client</div>
      <div className="space-y-1">
        <p className="text-xs font-medium">Local (Claude Desktop / stdio)</p>
        <div className="flex items-center gap-2">
          <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 text-xs">python -m stoa.mcp</code>
          <CopyButton value="python -m stoa.mcp" />
        </div>
        <p className="text-[11px] text-muted-foreground">Runs on your machine — trusted locally, no token needed.</p>
      </div>
      <div className="space-y-1">
        <p className="text-xs font-medium">Remote (HTTPS)</p>
        <div className="flex items-center gap-2">
          <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 text-xs">{remote}</code>
          <CopyButton value={remote} />
        </div>
        <p className="text-[11px] text-muted-foreground">
          Paste a token above as an <code>Authorization: Bearer</code> header in your MCP client.
        </p>
      </div>
      <p className="text-[11px] text-muted-foreground">
        For seamless file ingestion, connect stoa locally (stdio) — it reads files off your disk.
        Remote clients ingest files too: automatically on code-capable agents, or via a one-click
        upload link otherwise.
      </p>
    </div>
  );
}

export function TokensPanel() {
  const [tokens, setTokens] = useState<TokenRow[]>([]);
  const [brains, setBrains] = useState<Brain[]>([]);
  const [fresh, setFresh] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [scope, setScope] = useState("read");
  const [brainScope, setBrainScope] = useState("");   // "" = all my brains (null server-side)
  const [expiry, setExpiry] = useState("");            // "" = never expires
  const [minting, setMinting] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const refresh = () => listTokens().then(setTokens).catch(() => setTokens([]));
  useEffect(() => {
    refresh();
    listBrains().then(setBrains).catch(() => setBrains([]));
  }, []);

  const mint = async () => {
    setMinting(true); setErr(null); setFresh(null);
    try {
      const days = expiry.trim() ? Number(expiry.trim()) : null;
      const r = await createToken(name.trim(), scope, brainScope || null, days);
      setFresh(r.token);
      setName(""); setExpiry("");
      refresh();
    } catch (e) {
      // Surface the server's reason when it's the access ceiling (a read-grantee minting write for a
      // brain they only read) — the message ("a token cannot grant more access…") is the actionable
      // one, not a generic retry. request() throws `Error("API 403: <detail>")`.
      const msg = e instanceof Error ? e.message : "";
      setErr(/more access/i.test(msg)
        ? "A token can’t grant more access than you have on that brain."
        : "Couldn’t mint a token. Try again.");
    } finally {
      setMinting(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <KeyRound className="size-4" aria-hidden />
        <h4 className="font-medium">Access tokens (CLI / MCP)</h4>
      </div>
      <p className="text-xs text-muted-foreground">
        Tokens let an agent or the CLI reach your brains over MCP. Give one the least scope it needs
        and revoke it the moment a client no longer uses it.
      </p>

      {/* Mint block */}
      <div className="space-y-2 rounded-lg border border-border/60 p-3">
        <div className="grid grid-cols-2 gap-2">
          <div className="col-span-2 space-y-1">
            <Label htmlFor="tok-name">Name</Label>
            <Input id="tok-name" placeholder="token name — e.g. laptop agent" value={name}
                   onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="tok-scope">Scope</Label>
            <select id="tok-scope" value={scope} onChange={(e) => setScope(e.target.value)}
                    className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50">
              <option value="read">read — ask &amp; look up</option>
              <option value="write">write — also ingest</option>
            </select>
            {/* Access ceiling: a token can never grant more than the caller holds on a brain. The
                server enforces it (403 on an over-scoped mint); this line sets the expectation up
                front, especially for a brain a collaborator only has read access to. */}
            <p className="text-[11px] text-muted-foreground">
              A token can’t grant more access than you have.
            </p>
          </div>
          <div className="space-y-1">
            <Label htmlFor="tok-expiry">Expires in (days)</Label>
            <Input id="tok-expiry" type="number" min={1} placeholder="never" value={expiry}
                   onChange={(e) => setExpiry(e.target.value)} />
          </div>
          <div className="col-span-2 space-y-1">
            <Label htmlFor="tok-brain">Brain scope</Label>
            <select id="tok-brain" value={brainScope} onChange={(e) => setBrainScope(e.target.value)}
                    className="flex h-9 w-full rounded-md border border-input bg-transparent px-3 py-1 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50">
              <option value="">all my brains</option>
              {brains.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
            </select>
          </div>
        </div>
        <div className="flex justify-end">
          <Button type="button" disabled={minting} onClick={() => void mint()}>
            {minting && <Loader2 className="size-4 animate-spin" aria-hidden />} Mint token
          </Button>
        </div>
        {err && <p className="text-xs text-destructive">{err}</p>}
      </div>

      {/* Fresh-token reveal — shown exactly once */}
      {fresh && (
        <Alert>
          <AlertTitle>Copy now — shown once, never again</AlertTitle>
          <AlertDescription>
            <div className="flex w-full items-center gap-2">
              <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 text-xs">{fresh}</code>
              <CopyButton value={fresh} />
            </div>
            <p className="text-[11px]">stoa never stores the raw token — if you lose it, revoke and mint a new one.</p>
          </AlertDescription>
        </Alert>
      )}

      {/* List */}
      {tokens.length === 0 ? (
        <p className="text-xs text-muted-foreground">No tokens yet.</p>
      ) : (
        <ul className="space-y-2">
          {tokens.map((t) => <TokenItem key={t.id} token={t} onChanged={refresh} />)}
        </ul>
      )}

      <ConnectGuidance />
    </div>
  );
}
