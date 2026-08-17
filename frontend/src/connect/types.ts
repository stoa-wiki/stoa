import type { LucideIcon } from "lucide-react";

export type AuthKind = "pat" | "oauth";

export interface ConfigFileInstall {
  kind: "config-file";
  path: string;                 // where the user puts it, e.g. ".cursor/mcp.json"
  format: "json" | "yaml";
  // A flat top-level key ("mcpServers"/"servers"/"mcp_servers"), OR a DOTTED path ("mcp.servers")
  // for a nested native shape — openclaw's ~/.openclaw/openclaw.json nests `servers` under `mcp`.
  wrapperKey: "mcpServers" | "servers" | "mcp_servers" | "mcp.servers";
  urlField: "url" | "serverUrl";
  transportTag: "http" | "streamable-http" | null;   // null = omit a type/transport field
  transportKey?: "type" | "transport";  // KEY name for transportTag (default "type"); openclaw uses "transport"
  secretInput?: boolean;        // emit VS Code's `inputs` secret prompt (${input:stoa-pat}) instead of a raw token
}
export interface CliInstall { kind: "cli-command"; template: string; }  // {{url}}/{{pat}} placeholders
export interface DeeplinkInstall {
  kind: "deeplink";
  scheme: "cursor" | "vscode" | "windsurf" | "kiro";
  encode: "base64" | "urlencode";
}
// A human step-list (no machine-rendered config). `needsToken` distinguishes the two kinds of
// ui-steps client: OAuth-consent clients (ChatGPT/Claude.ai) mint NOTHING — the steps are a browser
// sign-in with no field to paste a token — so they omit the flag (default false). A header/PAT client
// (Amazon Quick) has the user paste a minted `Authorization: Bearer <PAT>` header per the steps, so it
// sets `needsToken: true` — the wizard/dialog then surfaces the inline mint control alongside the steps.
// This is explicit + declarative, not inferred from authMethods (which says what a client CAN use, not
// what THESE rendered steps consume).
export interface UiStepsInstall { kind: "ui-steps"; steps: string[]; needsToken?: boolean; }

export type InstallMethod = ConfigFileInstall | CliInstall | DeeplinkInstall | UiStepsInstall;

// A caveat is either a plain string OR a richer form flagged `docOnly`. `docOnly` caveats are correct
// in the GENERATED docs (a static reader who ISN'T in the app), but wrong/contradictory inside the
// live in-app wizard — e.g. "the one-click link is illustrative… use the Add-to-X button in stoa's
// in-app /connect gallery" is nonsense to a user who is already IN the gallery with a real-host button.
// The generator emits every caveat (docOnly text included); the wizard result card filters docOnly out.
export interface DocOnlyCaveat { text: string; docOnly: true; }
export type Caveat = string | DocOnlyCaveat;

/** The plain text of a caveat (string form is itself the text; richer form carries `.text`). */
export function caveatText(c: Caveat): string {
  return typeof c === "string" ? c : c.text;
}
/** True for caveats authored for the STATIC docs only — excluded from the live in-app wizard card. */
export function isDocOnly(c: Caveat): boolean {
  return typeof c !== "string" && c.docOnly === true;
}

export interface ClientEntry {
  id: string;
  name: string;
  icon: LucideIcon;
  category: "editor" | "chat-client" | "agent" | "cli";
  familyId?: string;                // wizard Q1 groups multi-surface products (e.g. Claude) into one tile
  authMethods: AuthKind[];          // best-first; first is the recommended one
  install: InstallMethod[];
  stdio?: { command: string; args: string[] };
  reachability: "any" | "public-only";   // public-only ⇒ warn on a localhost/private origin
  caveats: Caveat[];
  toolLimitNote?: string;
  docSlug: string;                  // → docs/connect/<slug>.md
}
