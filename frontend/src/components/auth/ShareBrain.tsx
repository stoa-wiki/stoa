import { useEffect, useState } from "react";
import { Info, Loader2, Users, UsersRound, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import {
  addGrant, addGroupGrant, getAuthConfig, listGrants, listGroupGrants, removeGrant, removeGroupGrant,
  type Grant, type GroupGrant,
} from "../../api/auth";

/**
 * Share a brain. Reskinned onto the design system (was a raw-HTML stub): a grant list with
 * per-row revoke + an add-by-email row (read / write). Owner/viewer/editor semantics + fences live
 * server-side; this is the UI over the shipped grants API.
 *
 * Two ways to share: with a PERSON (by email) and with a GROUP (an IdP/SSO group name). The
 * whole group SECTION only appears when the deployment actually configured groups (the /auth/config
 * `group_sharing` capability flag — true iff a configured OIDC provider declares a groups claim), so
 * an everyday self-hoster with auth on but no groups never sees a confusing group-sharing control.
 * Within that section, listing is write-visible but adding/removing a group grant is OWNER-only
 * server-side (a group grant re-shares to a whole IdP group, transitively, on the owner's keys), so
 * a non-owner never sees an add/remove control that would only 403. People sharing is always shown.
 */

// The human-readable tag for a grant: prefer the display name, then the email, then a short slice of
// the raw UUID — so a collaborator reads as "Reader Person" / "reader@x.io", never a bare uuid.
function grantLabel(g: Grant): string {
  return g.display_name || g.email || `${g.identity_id.slice(0, 8)}…`;
}

// One share row: the human tag + role, with a revoke "X" gated behind a confirm dialog. The confirm
// spells out the access-based cascade — removing access also disables the tokens they used to reach
// this brain — so the owner understands the full blast radius before committing (never a silent X).
function GrantRow({ brainId, grant, onChanged }: { brainId: string; grant: Grant; onChanged: () => void }) {
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const label = grantLabel(grant);

  const revoke = async () => {
    setBusy(true); setErr(null);
    try {
      await removeGrant(brainId, grant.identity_id);
      setConfirmOpen(false);
      onChanged();
    } catch {
      setErr("Couldn’t remove access. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex items-center gap-2 rounded-md border border-border bg-secondary px-2.5 py-1.5 text-sm">
      <span className="min-w-0 flex-1 truncate">{label}</span>
      <span className="text-xs text-muted-foreground">{grant.role}</span>
      <Button
        variant="ghost" size="icon" className="size-6 text-destructive"
        aria-label={`Remove ${label}`}
        onClick={() => setConfirmOpen(true)}
      >
        <X className="size-3.5" aria-hidden />
      </Button>
      {err && <span className="text-xs text-destructive">{err}</span>}

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Remove access for {label}?</DialogTitle>
            <DialogDescription>
              They’ll lose access to this brain immediately. Removing access also disables the tokens
              they used to reach this brain.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirmOpen(false)}>Cancel</Button>
            <Button variant="destructive" disabled={busy} onClick={() => void revoke()}>
              {busy && <Loader2 className="size-4 animate-spin" aria-hidden />} Remove access
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </li>
  );
}

// One GROUP share row: the group name + role, with an owner-only remove "X" behind a confirm dialog
// (mirrors GrantRow). The confirm reflects the group model — access is re-checked from login on every
// request, so removing the grant cuts the whole group off on their next request (no per-token cascade,
// unlike an individual grant). For a non-owner the X is simply not rendered (the row is read-only).
function GroupGrantRow(
  { brainId, grant, canManage, onChanged }:
  { brainId: string; grant: GroupGrant; canManage: boolean; onChanged: () => void },
) {
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const revoke = async () => {
    setBusy(true); setErr(null);
    try {
      await removeGroupGrant(brainId, grant.group_name);
      setConfirmOpen(false);
      onChanged();
    } catch {
      setErr("Couldn’t remove access. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="flex items-center gap-2 rounded-md border border-border bg-secondary px-2.5 py-1.5 text-sm">
      <span className="min-w-0 flex-1 truncate">{grant.group_name}</span>
      <span className="text-xs text-muted-foreground">{grant.role}</span>
      {canManage && (
        <Button
          variant="ghost" size="icon" className="size-6 text-destructive"
          aria-label={`Remove group ${grant.group_name}`}
          onClick={() => setConfirmOpen(true)}
        >
          <X className="size-3.5" aria-hidden />
        </Button>
      )}
      {err && <span className="text-xs text-destructive">{err}</span>}

      <Dialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Stop sharing with {grant.group_name}?</DialogTitle>
            <DialogDescription>
              Everyone in this group will lose access to this brain the next time they make a request.
              You can share with the group again at any time.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setConfirmOpen(false)}>Cancel</Button>
            <Button variant="destructive" disabled={busy} onClick={() => void revoke()}>
              {busy && <Loader2 className="size-4 animate-spin" aria-hidden />} Remove access
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </li>
  );
}

// The owner-only add-a-group row: a group-name input + read/write select + Share button (mirrors the
// add-by-email row). Errors are surfaced inline (a 422 for an empty/over-long name, a 403 if the
// owner check ever races) rather than thrown away, and the button shows a spinner while in flight.
function GroupAddRow({ brainId, onAdded }: { brainId: string; onAdded: () => void }) {
  const [group, setGroup] = useState("");
  const [role, setRole] = useState("read");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const share = async () => {
    setBusy(true); setErr(null);
    try {
      await addGroupGrant(brainId, group.trim(), role);
      setGroup("");
      onAdded();
    } catch {
      setErr("Couldn’t share with that group. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-1.5">
      {/* Mobile: stack so the (often long) group-name input gets a full-width line instead of being
          squeezed to ~120px beside the role select + Share button. sm+ is the original single row. */}
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <Input
          placeholder="group name (e.g. partner-org)"
          value={group}
          maxLength={255}
          onChange={(e) => setGroup(e.target.value)}
          className="flex-1"
        />
        <div className="flex items-center gap-2">
          <Select value={role} onValueChange={setRole}>
            <SelectTrigger aria-label="Group role" className="w-[100px]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="read">read</SelectItem>
              <SelectItem value="write">write</SelectItem>
            </SelectContent>
          </Select>
          <Button className="max-sm:flex-1" disabled={!group.trim() || busy} onClick={() => void share()}>
            {busy && <Loader2 className="size-4 animate-spin" aria-hidden />} Share
          </Button>
        </div>
      </div>
      {err && <p className="text-xs text-destructive">{err}</p>}
    </div>
  );
}

// `isOwner` gates the OWNER-only group affordances (add row + per-row remove). It defaults to false —
// fail-closed, mirroring useMe's resilient default (never surface an owner-only control unless we
// positively know the caller owns this brain). SettingsTab passes the per-brain owner signal
// (`!brain.shared`), the SAME signal its Danger Zone / Export gate on, so this stays in lockstep with
// the server's require_brain_owner check on POST/DELETE group-grants (no dangling 403 button).
export function ShareBrain({ brainId, isOwner = false }: { brainId: string; isOwner?: boolean }) {
  const [grants, setGrants] = useState<Grant[]>([]);
  const [groupGrants, setGroupGrants] = useState<GroupGrant[]>([]);
  // Does THIS deployment even HAVE group sharing? True only when a configured OIDC provider declares a
  // groups claim (the /auth/config `group_sharing` capability). Group capture is opt-in on the backend
  // (a provider's groups_claim defaults to unset), so an everyday self-hoster with auth on but no
  // groups configured never sees the group-sharing control. Fail-CLOSED default (false) — never
  // surface the section on a guess. Fetched via useEffect+useState to mirror AuthGate/useAuthEnabled's
  // config-fetch pattern (so ShareBrain needs no react-query QueryClient to render).
  const [groupSharing, setGroupSharing] = useState(false);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("read");
  const refresh = () => listGrants(brainId).then(setGrants).catch(() => setGrants([]));
  // The group list is write-visible; a read-only viewer's GET 403s, so fall back to empty (same
  // fail-soft posture as the people list) rather than surfacing a scary error.
  const refreshGroups = () =>
    listGroupGrants(brainId).then(setGroupGrants).catch(() => setGroupGrants([]));

  // Learn the group-sharing capability once (ShareBrain always renders inside AuthGate, so auth is
  // already on when we mount). Fail-closed to false on error — the section stays hidden.
  useEffect(() => {
    let alive = true;
    getAuthConfig()
      .then((c) => { if (alive) setGroupSharing(c.group_sharing); })
      .catch(() => { /* keep the fail-closed default (false) */ });
    return () => { alive = false; };
  }, []);

  // People sharing is always shown (unchanged). The GROUP list is fetched ONLY when the deployment
  // actually configured groups — no needless call/section for a no-groups deployment.
  useEffect(() => { refresh(); }, [brainId]);
  useEffect(() => { if (groupSharing) refreshGroups(); }, [brainId, groupSharing]);

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <Users className="size-4 text-muted-foreground" aria-hidden />
        <h4 className="text-sm font-medium">Share this brain</h4>
      </div>

      {grants.length > 0 ? (
        <ul className="space-y-1.5">
          {grants.map((g) => (
            <GrantRow key={g.identity_id} brainId={brainId} grant={g} onChanged={refresh} />
          ))}
        </ul>
      ) : (
        <p className="text-xs text-muted-foreground">No people have access yet.</p>
      )}

      {/* Mobile: stack so the email input gets a full-width line instead of being squeezed beside the
          role select + Share button; sm+ is the original single row. */}
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <Input
          placeholder="teammate email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="flex-1"
        />
        <div className="flex items-center gap-2">
          <Select value={role} onValueChange={setRole}>
            <SelectTrigger aria-label="Role" className="w-[100px]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="read">read</SelectItem>
              <SelectItem value="write">write</SelectItem>
            </SelectContent>
          </Select>
          <Button
            className="max-sm:flex-1"
            disabled={!email.trim()}
            onClick={() => addGrant(brainId, email, role).then(() => { setEmail(""); refresh(); })}
          >
            Share
          </Button>
        </div>
      </div>

      {/* Share with a GROUP — an IdP/SSO group instead of a named person. The whole section is
          gated on `groupSharing`: it only renders when the deployment configured groups (a provider
          with a groups claim), so a no-groups self-hoster never sees a group control. */}
      {groupSharing && (
        <>
          <div className="mt-4 flex items-center gap-2 border-t border-border/60 pt-4">
            <UsersRound className="size-4 text-muted-foreground" aria-hidden />
            <h4 className="text-sm font-medium">Share with a group</h4>
          </div>
          <p className="text-xs leading-relaxed text-muted-foreground">
            Everyone in an identity-provider group (like an SSO or LDAP group) gets access. Membership is
            read from each person’s login, so it updates the next time they sign in — and if someone leaves
            the group, they lose access.
          </p>

          {groupGrants.length > 0 ? (
            <ul className="space-y-1.5">
              {groupGrants.map((g) => (
                <GroupGrantRow
                  key={g.group_name} brainId={brainId} grant={g} canManage={isOwner} onChanged={refreshGroups}
                />
              ))}
            </ul>
          ) : (
            <p className="text-xs text-muted-foreground">No groups have access yet.</p>
          )}

          {/* Owner-only: adding a group grant is server-side owner-only, so a non-owner never sees this. */}
          {isOwner && <GroupAddRow brainId={brainId} onAdded={refreshGroups} />}
        </>
      )}

      {/* Transparency footnote for the WHOLE panel (people AND groups): WRITE isn't only edit — it also
          unlocks forking. The hairline + Info icon detach it from the group block so it reads as a note
          about ANY write grant, not a group-only caveat. Core sentence unchanged (contract). */}
      <p className="flex items-start gap-2 border-t border-border/60 pt-3 text-xs leading-relaxed text-muted-foreground">
        <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
        <span>Write access also lets a collaborator copy (fork) this brain.</span>
      </p>
    </div>
  );
}
