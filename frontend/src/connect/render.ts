// Pure functions that reshape one canonical server config into each client's exact file/command/
// deeplink. NO token ever enters a deeplink URL: renderDeeplink takes only {name,url}; the PAT
// lives in copied config TEXT (renderConfigFile/renderCliCommand) which the user pastes into a file.
import type { ConfigFileInstall, DeeplinkInstall } from "./types";

interface Stdio { command: string; args: string[]; }

interface WithPat { name: string; url: string; pat: string; }
interface NoPat { name: string; url: string; }

// Rendering options shared by the config/CLI renderers. `tokenless` = the stoa this config targets
// runs without auth (STOA_AUTH_MODE=none), so its /mcp resolves the implicit local owner WITHOUT a
// bearer. In that mode we emit NO Authorization header / no `--header` clause / no VS Code secret
// prompt — a `<YOUR-STOA-PAT>` there would be dead (there's no token to mint, and none is needed).
interface RenderOpts { tokenless?: boolean; }

// A minimal, dependency-free YAML emitter for the one shape we produce (hermes). Kept tiny on
// purpose — we control the exact structure, so we don't pull in a YAML lib. When `tokenless`, the
// headers block is omitted entirely (a none-mode stoa needs no Authorization header).
function toYaml(name: string, urlField: string, url: string, pat: string, tokenless: boolean): string {
  const lines = ["mcp_servers:", `  ${name}:`, `    ${urlField}: "${url}"`];
  if (!tokenless) lines.push("    headers:", `      Authorization: "Bearer ${pat}"`);
  lines.push("");
  return lines.join("\n");
}

// When secretInput is set (VS Code), the token is collected via an `inputs` prompt at connect time
// and referenced as ${input:stoa-pat} — so a commonly-committed .vscode/mcp.json never carries a
// real secret. Every other client keeps the copy-paste-with-real-token flow (their configs aren't
// typically committed / are files the user controls).
const SECRET_INPUT_ID = "stoa-pat";
const SECRET_INPUT_REF = `\${input:${SECRET_INPUT_ID}}`;

/** The canonical server-entry object (the value under the server name) for JSON clients. `authValue`
 * is the header value (raw `Bearer <pat>` or a `${input:…}` reference), or null to OMIT the headers
 * block entirely (tokenless / none-mode stoa — no bearer needed). */
function serverEntry(inst: ConfigFileInstall, url: string, authValue: string | null): Record<string, unknown> {
  const entry: Record<string, unknown> = {};
  // The transport KEY depends on the client's format: VS Code / Claude Code use `type`, openclaw
  // uses `transport` (its documented key — omitting it defaults to the deprecated sse transport).
  if (inst.transportTag) entry[inst.transportKey ?? "type"] = inst.transportTag;
  entry[inst.urlField] = url;
  if (authValue !== null) entry.headers = { Authorization: authValue };
  return entry;
}

/**
 * Wrap the per-server map under a client's `wrapperKey`, supporting a DOTTED key for a NESTED shape.
 * A flat key ("mcpServers"/"servers") lands the servers map at the top level:
 *   `{ mcpServers: { stoa: … } }`.
 * A dotted key ("mcp.servers") builds the nested object openclaw's native config uses:
 *   `{ mcp: { servers: { stoa: … } } }`.
 * Kept dependency-free — we only ever build a fresh object from a fixed segment list.
 */
function wrapUnderKey(wrapperKey: string, servers: Record<string, unknown>): Record<string, unknown> {
  const segments = wrapperKey.split(".");
  const doc: Record<string, unknown> = {};
  let node = doc;
  for (let i = 0; i < segments.length - 1; i++) {
    const next: Record<string, unknown> = {};
    node[segments[i]] = next;
    node = next;
  }
  node[segments[segments.length - 1]] = servers;
  return doc;
}

export function renderConfigFile(
  inst: ConfigFileInstall, { name, url, pat }: WithPat, { tokenless = false }: RenderOpts = {},
): string {
  if (inst.format === "yaml") return toYaml(name, inst.urlField, url, pat, tokenless);
  // Tokenless (none-mode) ⇒ no auth header at all, and no VS Code inputs prompt (nothing to collect).
  const authValue = tokenless ? null : (inst.secretInput ? `Bearer ${SECRET_INPUT_REF}` : `Bearer ${pat}`);
  const doc: Record<string, unknown> = {};
  if (inst.secretInput && !tokenless) {
    // VS Code's inputs prompt: collected once, kept out of the committed file (password: true masks it).
    doc.inputs = [{ id: SECRET_INPUT_ID, type: "promptString",
                    description: "stoa Personal Access Token", password: true }];
  }
  // Wrap under the client's key — flat ("mcpServers") stays top-level; a dotted key ("mcp.servers")
  // nests (openclaw's native ~/.openclaw/openclaw.json). Object.assign keeps `inputs` (VS Code) first.
  Object.assign(doc, wrapUnderKey(inst.wrapperKey, { [name]: serverEntry(inst, url, authValue) }));
  return JSON.stringify(doc, null, 2);
}

export function renderCliCommand(
  template: string, { url, pat }: { url: string; pat: string }, { tokenless = false }: RenderOpts = {},
): string {
  // A none-mode stoa needs no bearer, so strip the trailing `--header "Authorization: Bearer {{pat}}"`
  // clause (with its leading whitespace) rather than leave a dead `<YOUR-STOA-PAT>` in the command.
  const t = tokenless
    ? template.replace(/\s*--header\s+"Authorization:\s*Bearer\s+\{\{pat\}\}"/, "")
    : template;
  return t.replaceAll("{{url}}", url).replaceAll("{{pat}}", pat);
}

/**
 * The LOCAL-STDIO config snippet: a copy-and-go config that launches stoa as a local
 * subprocess — `{ command, args }`, NO url, NO token/headers (stdio is tokenless machine trust). It
 * BORROWS the client's existing JSON/YAML shape from a config-file install so the wrapperKey + format
 * match what that client expects (Claude Code → `mcpServers`, VS Code → `servers`, hermes → YAML
 * `mcp_servers`). No new source of truth — the config-file entry already encodes the client's shape;
 * this reuses it for the stdio case instead of the remote (url+headers) case.
 */
export function renderStdioConfig(stdio: Stdio, inst: ConfigFileInstall, name = "stoa"): string {
  if (inst.format === "yaml") {
    return [
      `${inst.wrapperKey}:`,
      `  ${name}:`,
      `    command: "${stdio.command}"`,
      "    args:",
      ...stdio.args.map((a) => `      - "${a}"`),
      "",
    ].join("\n");
  }
  // Same wrapping as the remote case: a dotted key ("mcp.servers") nests (openclaw's native
  // stdio server config lives under the SAME nested key as its remote one).
  const doc = wrapUnderKey(inst.wrapperKey, { [name]: { command: stdio.command, args: stdio.args } });
  return JSON.stringify(doc, null, 2);
}

/**
 * The config object embedded in a deeplink — DELIBERATELY tokenless.
 * Scheme-aware: Cursor/VS Code carry `{type:"http", url}`; Kiro infers "remote" from the presence
 * of `url` and treats a `type` field as invalid/confusing, so its payload is `{url}` ONLY.
 * URL-safety assumption (enforced by the cursor branch guard below): this fixed {type,url} payload,
 * with a validated https origin, never yields `+` or `/` in its base64, so Cursor's RAW standard
 * base64 rides in the query string URL-safely without re-encoding. If this payload ever grows a
 * field whose bytes can produce `+`//` (e.g. binary or arbitrary user text), switch to a URL-safe
 * encoding for the cursor deeplink rather than trusting raw base64.
 */
function deeplinkConfig({ url }: NoPat, scheme: DeeplinkInstall["scheme"]): Record<string, unknown> {
  // Kiro has no `type` field (it infers remote from `url`); every other scheme keeps `type:"http"`.
  return scheme === "kiro" ? { url } : { type: "http", url };
}

export function renderDeeplink(inst: DeeplinkInstall, args: NoPat): string {
  const cfg = deeplinkConfig(args, inst.scheme);
  const json = JSON.stringify(cfg);
  if (inst.scheme === "cursor") {
    // Cursor expects STANDARD base64 (not URL-safe, not encodeURIComponent'd), so we keep it raw
    // and instead fail loudly if the payload ever grows into URL-unsafe bytes — a silent break
    // would corrupt the config for only the subset of users whose payload happened to hit `+`//`.
    const b64 = btoa(json);
    if (/[+/]/.test(b64)) {
      throw new Error(
        "cursor deeplink base64 contains URL-unsafe chars (+//) — the config payload grew beyond " +
        "the URL-safe {type,url} shape; switch to a URL-safe encoding before shipping.");
    }
    return `cursor://anysphere.cursor-deeplink/mcp/install?name=${encodeURIComponent(args.name)}&config=${b64}`;
  }
  if (inst.scheme === "vscode") {
    return `https://insiders.vscode.dev/redirect/mcp/install?name=${encodeURIComponent(args.name)}&config=${encodeURIComponent(json)}`;
  }
  if (inst.scheme === "kiro") {
    // Kiro's one-click "Add to Kiro" HTTPS link: url-encoded per-server JSON (like VS Code, NOT
    // base64 like Cursor). The config is `{url}` only — Kiro rejects/ignores a `type` field.
    return `https://kiro.dev/launch/mcp/add?name=${encodeURIComponent(args.name)}&config=${encodeURIComponent(json)}`;
  }
  // windsurf: registry deeplink carries only the server name (no inline config)
  return `windsurf://windsurf-mcp-registry?serverName=${encodeURIComponent(args.name)}`;
}

/** Inverse of renderDeeplink's config encoding — used by tests to prove the round-trip + no-token. */
export function decodeDeeplinkConfig(link: string, encode: "base64" | "urlencode"): Record<string, unknown> {
  const cfg = new URL(link.replace(/^cursor:\/\//, "https://cursor.invalid/")).searchParams.get("config") ?? "";
  return JSON.parse(encode === "base64" ? atob(cfg) : decodeURIComponent(cfg));
}
