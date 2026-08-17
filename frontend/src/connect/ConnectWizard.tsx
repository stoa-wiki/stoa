import { useEffect, useState } from "react";
import { motion } from "motion/react";
import { Check, ChevronRight, Globe, HardDrive, KeyRound, Plug, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { CLIENTS, FALLBACK_ICON, FAMILIES } from "./registry";
import { isLocalCapable, resolveConnect, type Remedy, type StoaOriginKind } from "./resolve";
import { connectionPaths, type ConnectionPath } from "./paths";
import { Block, InstallMethods, NoAuthNote, TokenControl, isPrivateOrigin, useTokenControl } from "./InstallRenderer";
import { SkillCallout } from "./SkillCallout";
import { ClientLogo } from "./ClientLogos";
import { StepRail, ToolSurface, WriteSafetyNote } from "./ConnectBits";
import { renderStdioConfig } from "./render";
import { caveatText, isDocOnly, type ClientEntry } from "./types";

// The GUIDED connect wizard — the product-first front door to /connect. Click
// Connect → answer ≤3 dead-simple questions → land on ONE correct, copy-and-go result, never a dead
// path (the ChatGPT-on-localhost + Kiro-403 bugs are the motivation). The correctness lives in the
// pure resolver (resolve.ts) + derived paths (paths.ts); this component is the UI shell that asks the
// questions the resolver can't infer and renders the resolved result via the SHARED InstallRenderer
// (same rendering + token logic as the classic dialog — zero duplication, invariants preserved).

// Q1 display groups. A family (Claude) is ONE tile even though it ships several
// clients; a client with no familyId is its own tile. cli + agent share one "Terminal & agents" group.
const DISPLAY_GROUPS: { title: string; categories: ClientEntry["category"][] }[] = [
  { title: "Chat assistants", categories: ["chat-client"] },
  { title: "Editors & IDEs", categories: ["editor"] },
  { title: "Terminal & agents", categories: ["cli", "agent"] },
];

type Tile =
  | { kind: "family"; id: string; name: string; category: ClientEntry["category"]; icon: LucideIcon; sub?: string }
  | { kind: "client"; client: ClientEntry };

function familyMembers(id: string): ClientEntry[] {
  return CLIENTS.filter((c) => c.familyId === id);
}

// Build the Q1 tiles: one per family + one per unfamilied client. Families first, then single clients
// in registry order; grouping is by category.
//   • Family icon = the family's own `icon` (MessageSquare for Claude — under "Chat assistants"
//     the old first-member Terminal icon looked wrong), falling back to the first member's icon.
//   • Family `sub` = a one-line surface hint so a collapsed family tile signals its contents.
//   • `localOnly`: when the user takes the "pick an app that runs on your machine" remedy, Q1
//     is filtered to LOCAL-CAPABLE clients only — a family survives iff ANY member is local-capable,
//     and an unfamilied client iff it itself is. So the user can't re-pick a cloud-only app (ChatGPT/
//     Claude.ai/Amazon Quick) and hit the same incompatible wall.
function buildTiles(localOnly = false): Tile[] {
  const familyTiles: Tile[] = FAMILIES
    .filter((f) => !localOnly || familyMembers(f.id).some(isLocalCapable))
    .map((f) => ({
      kind: "family", id: f.id, name: f.name, category: f.category,
      icon: f.icon ?? familyMembers(f.id)[0]?.icon ?? FALLBACK_ICON, sub: f.sub,
    }));
  const singleTiles: Tile[] = CLIENTS
    .filter((c) => !c.familyId && (!localOnly || isLocalCapable(c)))
    .map((c) => ({ kind: "client", client: c }));
  return [...familyTiles, ...singleTiles];
}

function tileCategory(t: Tile): ClientEntry["category"] {
  return t.kind === "family" ? t.category : t.client.category;
}

// The wizard's single state machine. Each step carries exactly what its render needs.
type Step =
  | { name: "q1"; localOnly?: boolean }   // localOnly: filter Q1 to local-capable apps (the fork remedy)
  | { name: "q2"; familyId: string; familyName: string }
  | { name: "q3"; client: ClientEntry; paths: ConnectionPath[]; recommended: ConnectionPath }
  | { name: "result"; client: ClientEntry; path: ConnectionPath }
  | { name: "incompatible"; client: ClientEntry; reason: string; remedies: Remedy[] };

// A tappable tile (Q1 products, Q2 variants) — a lightweight card: a logo well, the name (+ an
// optional "Popular" chip), a small auth meta line ("Browser sign-in" / "Access token"), a trailing
// chevron, and a hover lift. When a real client id is known we render its brand logo (in a tile well)
// instead of the generic lucide icon; families without a per-client logo fall back to the lucide icon.
// `authMeta`/`featured` drive the per-tile detail line + Popular badge (families pass none — they're a
// "pick a surface" gateway).
function ChoiceTile({ icon: Icon, logoId, label, sub, authMeta, featured, onClick }: {
  icon: LucideIcon; logoId?: string; label: string; sub?: string;
  authMeta?: "oauth" | "pat"; featured?: boolean; onClick: () => void;
}) {
  return (
    <motion.div whileHover={{ y: -3 }}>
      <Card
        onClick={onClick} role="button" tabIndex={0}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); } }}
        className="h-full cursor-pointer flex-row items-center gap-3 p-[14px_15px] shadow-sm transition-colors hover:border-primary/30 hover:bg-surface-hover"
      >
        {logoId ? (
          <span className="grid size-10 shrink-0 place-items-center rounded-[11px] border border-border bg-secondary">
            <ClientLogo id={logoId} size={22} />
          </span>
        ) : (
          <span className="grid size-10 shrink-0 place-items-center rounded-[11px] border border-border bg-secondary">
            <Icon className="size-[22px]" aria-hidden />
          </span>
        )}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 truncate text-[14.5px] font-semibold">
            {label}
            {featured && (
              <span className="rounded bg-primary-soft px-1.5 py-px text-[9.5px] font-medium text-primary">
                Popular
              </span>
            )}
          </div>
          {authMeta ? (
            <div className="mt-0.5 flex items-center gap-1 truncate text-[11.5px] text-muted-foreground">
              {authMeta === "oauth"
                ? <><Globe className="size-3" aria-hidden /> Browser sign-in</>
                : <><KeyRound className="size-3" aria-hidden /> Access token</>}
            </div>
          ) : sub ? (
            <div className="mt-0.5 truncate text-[11.5px] text-muted-foreground">{sub}</div>
          ) : null}
        </div>
        <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      </Card>
    </motion.div>
  );
}

// The result card's header — the client's real logo in a tile well,
// the "Connect <name>" serif title, a meta line (auth style · where it connects), and a calm "Ready"
// chip. `transportLabel` is the human "On this machine" / "Over the internet" phrase for the meta line.
function ResultHeader({ client, isOAuth, transportLabel, transportIcon: TransportIcon }: {
  client: ClientEntry; isOAuth: boolean; transportLabel: string; transportIcon: LucideIcon;
}) {
  return (
    <div className="flex items-center gap-3">
      <span className="grid size-[46px] shrink-0 place-items-center rounded-xl border border-border bg-secondary">
        <ClientLogo id={client.id} size={26} />
      </span>
      <div className="min-w-0 flex-1">
        <div className="font-display text-[21px] leading-tight">Connect {client.name}</div>
        <div className="flex items-center gap-1.5 text-[12.5px] text-muted-foreground">
          {isOAuth
            ? <><Globe className="size-3" aria-hidden /> Browser sign-in</>
            : <><KeyRound className="size-3" aria-hidden /> Access token</>}
          <span className="opacity-40">·</span>
          <TransportIcon className="size-3" aria-hidden /> {transportLabel}
        </div>
      </div>
      <span className="flex items-center gap-1 rounded-full bg-secondary-brand-soft px-2 py-1 text-[11px] font-medium text-secondary-brand">
        <Check className="size-3" aria-hidden /> Ready
      </span>
    </div>
  );
}

// The RESULT CARD — the payoff. Given a resolved (client, path), render the ONE exact artifact:
//   • local-stdio → the tokenless `stoa mcp` machine-trust setup (no token control),
//   • remote → the client's remote install methods via the shared renderer + the inline token control
//     ONLY when the path needs a PAT (OAuth-only clients get guided consent, no token).
// Reuses InstallRenderer verbatim, so every security invariant (nothing minted until Generate; token
// never in a deeplink URL; snippet token matches scope) holds identically to the classic dialog.
// The card renders a styled header (logo +
// Ready chip + meta line), numbered steps ("N ·"), the calm read-only-by-default write-safety promise,
// the "What <client> can do with stoa" 5-tool surface, and the skill footer.
function ResultCard({ client, path, origin, authEnabled }: {
  client: ClientEntry; path: ConnectionPath; origin: string; authEnabled: boolean;
}) {
  const tc = useTokenControl(client.name);
  // Reset token state whenever the resolved client/path changes (the wizard reuses this component as
  // the user walks back and picks differently) — bumping the mint generation invalidates in-flight mints.
  useEffect(() => { tc.reset(); }, [client, path, tc.reset]);

  if (path.kind === "local-stdio") {
    const cmd = `${path.command} ${path.args.join(" ")}`.trim();  // "stoa mcp"
    // Copy-and-go: render the REAL stdio config JSON/YAML by borrowing this client's own
    // config-file shape (wrapperKey + format) — so the user copies a working `{ command, args }` block,
    // not just a bare command they then have to hand-assemble. Fall back to the bare command Block +
    // docs pointer only when the client has no config-file to borrow a shape from. Stdio is tokenless
    // machine trust — no token control here, ever.
    const cfgInstall = client.install.find((m) => m.kind === "config-file");
    const snippet = cfgInstall?.kind === "config-file"
      ? renderStdioConfig({ command: path.command, args: path.args }, cfgInstall)
      : null;
    return (
      <div className="mx-auto max-w-[620px] space-y-[18px]">
        <Card className="gap-[18px] p-[22px]">
          <ResultHeader client={client} isOAuth={false} transportLabel="On this machine" transportIcon={HardDrive} />
          <p className="text-xs leading-relaxed text-muted-foreground">
            {client.name} launches stoa as a local subprocess — no token, no public URL (machine trust).
          </p>
          {snippet && cfgInstall?.kind === "config-file" ? (
            <div className="space-y-2">
              <div className="key-label">Add to your config</div>
              <Block label={cfgInstall.path} code={snippet} />
              <p className="text-[11px] text-muted-foreground">
                Add this to {client.name}’s MCP config — it launches{" "}
                <code className="rounded bg-muted px-1 py-0.5">{cmd}</code> as a local (stdio) server. See{" "}
                <a href="/docs" className="underline">{client.name}’s local MCP config docs</a> for where it goes.
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              <div className="key-label">Run this</div>
              <Block label="Run this" code={cmd} />
              <p className="text-[11px] text-muted-foreground">
                Add stoa to {client.name} as a local (stdio) MCP server pointing at{" "}
                <code className="rounded bg-muted px-1 py-0.5">{cmd}</code>. See{" "}
                <a href="/docs" className="underline">{client.name}’s local MCP config docs</a> for exactly where
                that goes.
              </p>
            </div>
          )}
          <WriteSafetyNote clientName={client.name} />
          <p className="text-[11px] text-muted-foreground">
            <strong>Verify it connected:</strong> open {client.name} and ask it to search your brain — stoa’s
            tools should appear.
          </p>
        </Card>

        {/* What the client can do — the 5-tool MCP surface. */}
        <div className="space-y-2.5">
          <div className="key-label">What {client.name} can do with stoa</div>
          <ToolSurface />
        </div>

        {/* "Pairs with the connector" reminder: right after the user resolves their client, nudge
            them to add stoa's skill so the agent uses stoa well. Same callout as the page banner. */}
        <SkillCallout variant="footer" />
      </div>
    );
  }

  // remote
  const url = `${origin}/mcp`;
  // When auth is OFF (none mode), a PAT-needing path can't mint (the endpoint 400s) — so instead of
  // the dead token control we render the config TOKENLESS (a none-mode /mcp accepts the local owner)
  // and show the no-auth note. OAuth/browser-consent paths (needsPat === false) are unaffected —
  // though note a none-mode stoa can't complete an OAuth flow either (the AS is off), so their steps
  // simply won't connect until auth is enabled; the dead PAT mint was the actionable bug to fix here.
  const tokenless = path.needsPat && !authEnabled;
  const needsPat = path.needsPat && authEnabled;
  const isOAuth = !path.needsPat && client.authMethods[0] === "oauth";
  const warnPublic = client.reachability === "public-only" && isPrivateOrigin(origin);
  // A header/PAT client (Amazon Quick) is ui-steps only — it renders a step-list to follow, not a
  // copyable config/command block. Word the subtext for what's actually on screen: "paste the config"
  // fits config-file/cli clients; a token-consuming ui-steps client gets "follow the steps, paste the
  // token where they ask (the Authorization header)".
  const hasConfigBlock = path.methods.some((m) => m.kind === "config-file" || m.kind === "cli-command");
  // Numbered steps ("N ·"): the token step is step 1 when it's shown; the config/steps
  // block is the next number. OAuth/tokenless flows have no token step, so the config is step 1.
  let stepNo = 1;
  const transportLabel = origin && isPrivateOrigin(origin) && client.reachability === "any"
    ? "On this machine" : "Over the internet";
  const transportIcon = transportLabel === "On this machine" ? HardDrive : Globe;
  return (
    <div className="mx-auto max-w-[620px] space-y-[18px]">
      <Card className="gap-[18px] p-[22px]">
        <ResultHeader client={client} isOAuth={isOAuth} transportLabel={transportLabel} transportIcon={transportIcon} />

        {warnPublic && (
          <div className="flex gap-2.5 rounded-[10px] bg-warn-soft px-3 py-2.5">
            <Globe className="mt-px size-[15px] shrink-0 text-warn" aria-hidden />
            <div className="text-[12.5px] leading-relaxed text-ink-soft">
              {client.name} connects over the internet, so it needs a <b>public</b> stoa URL. The managed
              edition (coming soon) gives you one — or expose your self-hosted instance. Swap in your URL below.
            </div>
          </div>
        )}

        {tokenless && <NoAuthNote />}
        {needsPat && (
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
            {needsPat ? `${stepNo++} · ` : ""}
            {hasConfigBlock ? "Add to your config" : isOAuth ? "Add stoa as a connector" : "Follow these steps"}
          </div>
          <InstallMethods
            methods={path.methods} clientName={client.name} url={url}
            pat={tc.pat} usesPat={needsPat} warnPublic={warnPublic} origin={origin} tokenless={tokenless}
          />
          {isOAuth && (
            <p className="text-[11px] leading-relaxed text-muted-foreground">
              Paste this URL where {client.name} adds a connector, then approve access in your browser — no
              token to manage.
            </p>
          )}
        </div>

        <WriteSafetyNote clientName={client.name} />

        {/* Show only caveats that make sense IN-CONTEXT: `docOnly` caveats were authored for the static
            generated docs (e.g. "the one-click link is illustrative — use the in-app /connect gallery
            button"), which is nonsense to a user who is already in the gallery with a real-host button. */}
        {(() => {
          const shown = client.caveats.filter((c) => !isDocOnly(c));
          return shown.length > 0 ? (
            <ul className="space-y-1 text-[11px] text-muted-foreground">
              {shown.map((c, i) => <li key={i}>• {caveatText(c)}</li>)}
            </ul>
          ) : null;
        })()}

        <p className="text-[11px] text-muted-foreground">
          <strong>Verify it connected:</strong> ask {client.name} to search your brain — stoa’s tools should
          appear.
        </p>
      </Card>

      {/* What the client can do — the 5-tool MCP surface. */}
      <div className="space-y-2.5">
        <div className="key-label">What {client.name} can do with stoa</div>
        <ToolSurface />
      </div>

      {/* "Pairs with the connector" reminder: right after the user resolves their client, nudge
          them to add stoa's skill so the agent uses stoa well. Same callout as the page banner. */}
      <SkillCallout variant="footer" />
    </div>
  );
}

// The "Other" fallback — a client we haven't listed still connects, because stoa speaks
// one standard: the Model Context Protocol. Rather than a dead end, this card teaches the generic
// setup — point any MCP client at the real `<origin>/mcp` endpoint with a Bearer PAT — and expands
// inline to show the endpoint + a canonical config shape. Never a dead path for an unlisted app.
// Exported so the "All clients" grid reuses the exact same fallback (one source, both tabs).
export function OtherClientCard({ origin }: { origin: string }) {
  const [open, setOpen] = useState(false);
  const url = `${origin}/mcp`;
  const generic = `{
  "mcpServers": {
    "stoa": {
      "url": "${url}",
      "headers": { "Authorization": "Bearer <YOUR-STOA-PAT>" }
    }
  }
}`;
  return (
    <section className="space-y-2.5">
      <h3 className="key-label">Don’t see your app?</h3>
      <Card className="gap-3 p-[14px_15px]">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="flex items-center gap-3 text-left"
        >
          <span className="grid size-10 shrink-0 place-items-center rounded-[11px] border border-border bg-secondary text-muted-foreground">
            <Plug className="size-[22px]" aria-hidden />
          </span>
          <div className="min-w-0 flex-1">
            <div className="text-[14.5px] font-semibold">Other / any MCP client</div>
            <div className="mt-0.5 truncate text-[11.5px] text-muted-foreground">
              stoa speaks standard MCP — point any client at your endpoint.
            </div>
          </div>
          <ChevronRight className={`size-4 shrink-0 text-muted-foreground transition-transform ${open ? "rotate-90" : ""}`} aria-hidden />
        </button>
        {open && (
          <div className="space-y-3 border-t border-border pt-3">
            <p className="text-[12.5px] leading-relaxed text-muted-foreground">
              Any MCP-capable client connects the same way: add stoa as a <b>Streamable-HTTP</b> MCP server
              at the endpoint below, with a Personal Access Token as an <code className="rounded bg-muted px-1 py-0.5">Authorization: Bearer</code> header.
              Mint the token in <b>Settings → Access tokens</b> (read scope is enough to ask; write to add documents).
            </p>
            <div className="space-y-2">
              <div className="key-label">stoa MCP endpoint</div>
              <Block label="endpoint" code={url} />
            </div>
            <div className="space-y-2">
              <div className="key-label">Or a canonical MCP config</div>
              <Block label="mcp config" code={generic} />
            </div>
            <WriteSafetyNote />
            <p className="text-[11px] text-muted-foreground">
              Need the exact shape for a specific app? <a href="/docs" className="underline">Browse the connect docs</a> —
              or check that client’s “add an MCP server” instructions.
            </p>
          </div>
        )}
      </Card>
    </section>
  );
}

export function ConnectWizard({ origin, authEnabled = true }: { origin: string; authEnabled?: boolean }) {
  const originKind: StoaOriginKind = isPrivateOrigin(origin) ? "local" : "public";
  const [step, setStep] = useState<Step>({ name: "q1" });

  function chooseClient(client: ClientEntry) {
    const r = resolveConnect(client, originKind);
    if (r.kind === "ready") setStep({ name: "result", client, path: r.path });
    else if (r.kind === "choose-path") setStep({ name: "q3", client, paths: r.paths, recommended: r.recommended });
    else setStep({ name: "incompatible", client, reason: r.reason, remedies: r.remedies });
  }

  function chooseTile(t: Tile) {
    if (t.kind === "client") return chooseClient(t.client);
    const members = familyMembers(t.id);
    // Q2 only renders for a multi-surface family; a single-member family skips straight to resolve.
    if (members.length > 1) setStep({ name: "q2", familyId: t.id, familyName: t.name });
    else if (members[0]) chooseClient(members[0]);
  }

  const startOver = () => setStep({ name: "q1" });

  // "Start over" affordance shown on every step past Q1 (Q1 is the start).
  const StartOver = () => (
    <Button variant="ghost" size="sm" onClick={startOver}>Start over</Button>
  );

  if (step.name === "q1") {
    const localOnly = step.localOnly === true;
    const tiles = buildTiles(localOnly);
    return (
      <div className="space-y-6">
        <StepRail step={1} needsTransport />
        <div className="text-center">
          <h2 className="font-display text-[21px]">Which app do you want to use stoa in?</h2>
          <p className="mt-1 text-[13px] text-muted-foreground">
            {localOnly
              ? "Showing only apps that can connect to a stoa running on your machine."
              : "Pick the tool you already work in — the rest is one copy-paste."}
          </p>
        </div>
        {/* When filtered by the fork remedy, a "start over" clears the filter back to all apps. */}
        {localOnly && <div className="flex justify-center"><StartOver /></div>}
        {DISPLAY_GROUPS.map((g) => {
          const groupTiles = tiles.filter((t) => g.categories.includes(tileCategory(t)));
          if (!groupTiles.length) return null;
          return (
            <section key={g.title} className="space-y-2.5">
              <h3 className="key-label">{g.title}</h3>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {groupTiles.map((t) => {
                  const label = t.kind === "family" ? t.name : t.client.name;
                  const icon = t.kind === "family" ? t.icon : t.client.icon;
                  const sub = t.kind === "family" ? t.sub : undefined;
                  const key = t.kind === "family" ? `fam:${t.id}` : t.client.id;
                  // A single-surface client tile shows its real logo + auth meta line; a multi-surface
                  // family tile keeps its lucide icon + the "Web · Code" surface hint (no single brand
                  // logo represents "Claude" across Web + Code, and it's a gateway, not a connectable app).
                  const logoId = t.kind === "client" ? t.client.id : undefined;
                  const authMeta = t.kind === "client" ? t.client.authMethods[0] : undefined;
                  return (
                    <ChoiceTile key={key} icon={icon} logoId={logoId} label={label} sub={sub}
                      authMeta={authMeta} onClick={() => chooseTile(t)} />
                  );
                })}
              </div>
            </section>
          );
        })}
        {/* The "Other" fallback — never a dead end: a client we haven't listed still connects over the
            same standard MCP endpoint. Opens generic setup guidance. */}
        <OtherClientCard origin={origin} />
      </div>
    );
  }

  if (step.name === "q2") {
    const members = familyMembers(step.familyId);
    return (
      <div className="space-y-4">
        <StepRail step={1} needsTransport />
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-display text-[19px]">Which {step.familyName}?</h2>
          <StartOver />
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          {members.map((c) => (
            <ChoiceTile key={c.id} icon={c.icon} logoId={c.id} label={c.name}
              authMeta={c.authMethods[0]} onClick={() => chooseClient(c)} />
          ))}
        </div>
      </div>
    );
  }

  if (step.name === "q3") {
    return (
      <div className="space-y-5">
        <StepRail step={2} needsTransport />
        <div className="flex items-center justify-center gap-2.5">
          <ClientLogo id={step.client.id} size={22} />
          <h2 className="font-display text-[21px]">Where is your brain running?</h2>
        </div>
        <p className="text-center text-[13px] text-muted-foreground">
          That’s all we need to know to connect {step.client.name} — pick where stoa itself lives.
        </p>
        <div className="mx-auto grid max-w-[640px] grid-cols-1 gap-3 sm:grid-cols-2">
          {step.paths.map((p, i) => {
            const recommended = p.kind === step.recommended.kind;
            // Terracotta tone for the local path, verdigris for the remote path (the two-tone
            // "where does stoa live" cards). Icons + longer explanatory copy for the transport step.
            const local = p.kind === "local-stdio";
            const StepIcon = local ? HardDrive : Globe;
            const title = local ? "On this machine" : "On a server, over the internet";
            const why = local
              ? `You run stoa locally (docker compose up). ${step.client.name} talks to it right here — nothing leaves your device.`
              : `You’ve deployed stoa to a URL (your own cloud, or managed by us). ${step.client.name} reaches it from anywhere.`;
            const tone = local
              ? { fill: "bg-primary-soft", text: "text-primary" }
              : { fill: "bg-secondary-brand-soft", text: "text-secondary-brand" };
            return (
              <motion.div key={i} whileHover={{ y: -3 }}>
                <Card
                  role="button" tabIndex={0}
                  onClick={() => setStep({ name: "result", client: step.client, path: p })}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      setStep({ name: "result", client: step.client, path: p });
                    }
                  }}
                  className="h-full min-h-[168px] cursor-pointer gap-2.5 p-5 transition-colors hover:border-primary/30"
                >
                  <span className={`grid size-[42px] place-items-center rounded-xl ${tone.fill} ${tone.text}`}>
                    <StepIcon className="size-[21px]" aria-hidden />
                  </span>
                  <div className="flex-1">
                    <div className="flex items-center gap-2 font-display text-[18px]">
                      {title}
                      {recommended && (
                        <span className="rounded bg-primary-soft px-1.5 py-0.5 text-[10px] font-medium text-primary">
                          Recommended
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-[12.5px] leading-relaxed text-muted-foreground">{why}</p>
                  </div>
                  <span className={`flex items-center gap-1 text-[13px] font-semibold ${tone.text}`}>
                    Choose <ChevronRight className="size-3.5" aria-hidden />
                  </span>
                </Card>
              </motion.div>
            );
          })}
        </div>
        <div className="flex justify-center"><StartOver /></div>
      </div>
    );
  }

  if (step.name === "incompatible") {
    // The FORK card — never a dead end. NO endpoint/config is rendered here (a localhost /mcp URL would
    // be dead for a cloud client), only the reason + the two remedies.
    return (
      <div className="space-y-4">
        <StepRail step={2} needsTransport />
        <div className="flex items-center justify-between gap-2">
          <h2 className="font-display text-[19px]">Connect {step.client.name} to stoa</h2>
          <StartOver />
        </div>
        <Card className="gap-3 p-5">
          <p className="text-sm">{step.reason}</p>
          <div className="flex flex-wrap gap-2">
            {step.remedies.map((r, i) =>
              r.kind === "deploy-public" ? (
                // link to the self-host deploy docs (placeholder target — the affordance is what matters)
                <a key={i} href="/docs" className="inline-flex">
                  <Button size="sm">{r.label}</Button>
                </a>
              ) : (
                // "Pick an app that runs on your machine" → Q1 FILTERED to local-capable apps,
                // so the user can't re-pick a cloud-only client (ChatGPT/Claude.ai/Amazon Quick) and
                // hit the same incompatible wall.
                <Button key={i} variant="secondary" size="sm"
                  onClick={() => setStep({ name: "q1", localOnly: true })}>{r.label}</Button>
              ),
            )}
          </div>
        </Card>
      </div>
    );
  }

  // step.name === "result"
  return (
    <div className="space-y-4">
      <StepRail step={3} needsTransport={connectionPaths(step.client).length > 1} />
      <div className="flex items-center justify-center gap-2">
        <StartOver />
      </div>
      <ResultCard client={step.client} path={step.path} origin={origin} authEnabled={authEnabled} />
    </div>
  );
}
