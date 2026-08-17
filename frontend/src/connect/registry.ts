// SOURCE OF TRUTH for external per-client connect facts. Pure data.
// When a client changes its connection format, edit HERE and run `npm run gen:connect`.
import { Bot, Boxes, Code2, MessageSquare, Plug, SquareTerminal, Terminal, type LucideIcon } from "lucide-react";
import type { ClientEntry } from "./types";

// Product families for the guided wizard's Q1: a multi-surface product (only Claude today) is ONE
// tile even though it ships several clients; the wizard's Q2 (variant pick) renders only when a
// chosen family has >1 member. A client with no `familyId` is its own single tile. Ordered.
//   • `icon`: the family tile's own icon — without it the tile borrows its first member's
//     icon (Claude Code's Terminal), which looks wrong under "Chat assistants". MessageSquare fits.
//   • `sub`: a one-line surface hint so the collapsed family tile signals what it contains.
export const FAMILIES: {
  id: string; name: string; category: ClientEntry["category"]; icon?: LucideIcon; sub?: string;
}[] = [
  { id: "claude", name: "Claude", category: "chat-client", icon: MessageSquare, sub: "Web · Code" },
];

export const CLIENTS: ClientEntry[] = [
  {
    id: "claude-code", name: "Claude Code", icon: Terminal, category: "cli",
    familyId: "claude",
    authMethods: ["pat", "oauth"],
    install: [
      { kind: "cli-command",
        template: `claude mcp add --transport http stoa {{url}} --header "Authorization: Bearer {{pat}}"` },
      { kind: "config-file", path: ".mcp.json", format: "json",
        wrapperKey: "mcpServers", urlField: "url", transportTag: "http" },
    ],
    stdio: { command: "stoa", args: ["mcp"] },
    reachability: "any",
    caveats: ["A `url` entry with no `type` is a hard error — keep `\"type\": \"http\"`."],
    docSlug: "claude-code",
  },
  {
    id: "cursor", name: "Cursor", icon: Code2, category: "editor",
    authMethods: ["pat", "oauth"],
    install: [
      { kind: "deeplink", scheme: "cursor", encode: "base64" },
      { kind: "config-file", path: ".cursor/mcp.json", format: "json",
        wrapperKey: "mcpServers", urlField: "url", transportTag: null },
    ],
    reachability: "any",
    caveats: ["A hand-written `.cursor/mcp.json` is just `url` + `headers` (no `type` field); the one-click deeplink's encoded config includes `type: \"http\"` — both are valid ways to reach the same endpoint.",
              { docOnly: true, text: "The one-click link in Steps is illustrative (it carries `YOUR-STOA-HOST`). For a working link with your real host, use the **Add to Cursor** button in stoa's in-app /connect gallery — or just paste the `.cursor/mcp.json` config shown here." }],
    docSlug: "cursor",
  },
  {
    id: "vscode", name: "VS Code / Copilot", icon: SquareTerminal, category: "editor",
    authMethods: ["pat", "oauth"],
    install: [
      { kind: "deeplink", scheme: "vscode", encode: "urlencode" },
      { kind: "config-file", path: ".vscode/mcp.json", format: "json",
        wrapperKey: "servers", urlField: "url", transportTag: "http", secretInput: true },
    ],
    reachability: "any",
    caveats: ["Uses the `servers` key (not `mcpServers`).",
              "`.vscode/mcp.json` is often committed, so the token goes through an `inputs` prompt (`${input:stoa-pat}`) — VS Code asks for it once and never writes it to the file. Don't hardcode the PAT here.",
              { docOnly: true, text: "The one-click link in Steps is illustrative (it carries `YOUR-STOA-HOST`). For a working link with your real host, use the **Add to VS Code** button in stoa's in-app /connect gallery — or just paste the `.vscode/mcp.json` config shown here." }],
    docSlug: "vscode",
  },
  {
    id: "windsurf", name: "Windsurf", icon: Code2, category: "editor",
    authMethods: ["pat", "oauth"],
    install: [
      { kind: "config-file", path: "~/.codeium/windsurf/mcp_config.json", format: "json",
        wrapperKey: "mcpServers", urlField: "serverUrl", transportTag: null },
    ],
    reachability: "any",
    caveats: ["The URL field is `serverUrl` (not `url`)."],
    toolLimitNote: "100-tool cap (stoa's 5 tools are well within it).",
    docSlug: "windsurf",
  },
  {
    id: "kiro", name: "Kiro", icon: SquareTerminal, category: "editor",
    authMethods: ["pat", "oauth"],
    install: [
      { kind: "deeplink", scheme: "kiro", encode: "urlencode" },
      { kind: "config-file", path: ".kiro/settings/mcp.json", format: "json",
        wrapperKey: "mcpServers", urlField: "url", transportTag: null },
    ],
    reachability: "any",
    caveats: ["Kiro infers a remote server from the `url` field — there is no `type` field (don't add one).",
              "Enable MCP once in Kiro Settings (search \"MCP\"); config changes apply on save (no manual reload).",
              "The one-click 'Add to Kiro' link only works when stoa is on a public URL — Kiro's launch service rejects localhost/private hosts. For a local stoa, use the `.kiro/settings/mcp.json` config above (Kiro reaches localhost fine)."],
    docSlug: "kiro",
  },
  {
    id: "openclaw", name: "openclaw", icon: Bot, category: "agent",
    authMethods: ["pat", "oauth"],
    install: [
      { kind: "config-file", path: "~/.openclaw/openclaw.json", format: "json",
        wrapperKey: "mcp.servers", urlField: "url", transportTag: "streamable-http", transportKey: "transport" },
    ],
    stdio: { command: "stoa", args: ["mcp"] },
    reachability: "any",
    caveats: ["openclaw's transport key is `transport` (not `type`); omitting it defaults to the DEPRECATED sse — the config shown here sets `\"transport\": \"streamable-http\"` for you.",
              "This config lives under the nested `mcp.servers` key in `~/.openclaw/openclaw.json`. Prefer the CLI, which writes it for you: `openclaw mcp add --url <your-stoa-host>/mcp --transport streamable-http --header 'Authorization=Bearer <YOUR-STOA-PAT>'`.",
              "A static `Authorization` header and `auth: \"oauth\"` are MUTUALLY EXCLUSIVE per server — openclaw IGNORES a static header when `auth: \"oauth\"` is set. Use ONE: the PAT header shown here, OR OAuth (`openclaw mcp login`), not both."],
    docSlug: "openclaw",
  },
  {
    id: "hermes", name: "hermes", icon: Bot, category: "agent",
    authMethods: ["pat", "oauth"],
    install: [
      { kind: "config-file", path: "~/.hermes/config.yaml", format: "yaml",
        wrapperKey: "mcp_servers", urlField: "url", transportTag: null },
    ],
    stdio: { command: "stoa", args: ["mcp"] },
    reachability: "any",
    caveats: ["Run `/reload-mcp` after editing the config."],
    docSlug: "hermes",
  },
  {
    id: "amazon-quick", name: "Amazon Quick", icon: Boxes, category: "chat-client",
    authMethods: ["pat", "oauth"],
    install: [
      // needsToken: Quick's Remote-MCP dialog authenticates by a STATIC header the user pastes — the
      // steps have them mint a PAT and add `Authorization: Bearer <PAT>` under Headers. So (unlike an
      // OAuth-consent ui-steps client) these steps CONSUME a token → the wizard/dialog must offer the
      // inline mint control. Explicit flag, not inferred from authMethods (see UiStepsInstall).
      { kind: "ui-steps", needsToken: true, steps: [
        "Open Capabilities → add a Model Context Protocol connection → choose the **Remote** tab (\"connect to a remote MCP over HTTP\").",
        "Name it (e.g. \"stoa\") and set **URL** to your public stoa MCP endpoint (your stoa host + `/mcp`).",
        "Under **Headers**, click **+ Add header** → name `Authorization`, value `Bearer <YOUR-STOA-PAT>`. Mint the PAT in stoa → Settings → Access tokens (write scope if you'll add documents; read is enough to ask).",
        "Save. NOTE: pasting only the URL with no Authorization header returns **401 Unauthorized** — the header IS the auth on this surface.",
      ] },
    ],
    reachability: "public-only",
    caveats: ["Quick's Remote-MCP dialog authenticates via a **static header**, not a browser consent — add `Authorization: Bearer <PAT>` under Headers. (stoa also supports OAuth, but Quick's Remote form here connects by header/PAT.)",
              "Quick does NOT poll for schema changes — refresh / re-add the connection after stoa's tools change."],
    docSlug: "amazon-quick",
  },
  {
    id: "chatgpt", name: "ChatGPT", icon: MessageSquare, category: "chat-client",
    authMethods: ["oauth"],
    install: [
      { kind: "ui-steps", steps: [
        "Settings → Connectors → Advanced → enable Developer mode.",
        "Settings → Connectors → Create → point it at your stoa MCP endpoint URL (your stoa host + /mcp, from 'Before you start').",
        "Complete the browser sign-in/consent when prompted (stoa's OAuth).",
      ] },
    ],
    reachability: "public-only",
    caveats: ["ChatGPT is OAuth-ONLY — it cannot accept a pasted PAT.",
              "Requires Developer Mode; connects from OpenAI's cloud, so stoa needs a public URL."],
    docSlug: "chatgpt",
  },
  {
    id: "claude-ai", name: "Claude.ai (web)", icon: MessageSquare, category: "chat-client",
    familyId: "claude",
    authMethods: ["oauth"],
    install: [
      { kind: "ui-steps", steps: [
        "Settings → Connectors → Add custom connector.",
        "Paste your stoa MCP endpoint URL (your stoa host + /mcp) and click Add.",
        "Complete the browser sign-in/consent (stoa's OAuth).",
      ] },
    ],
    // No stdio: the web app runs in Anthropic's cloud and can't reach a localhost stoa.
    reachability: "public-only",
    caveats: ["Claude.ai (web) is OAuth-only — there's no field to paste a token, so use the browser consent.",
              "Claude.ai connects from Anthropic's cloud, so stoa needs a public URL (it can't reach localhost)."],
    docSlug: "claude-ai",
  },
];

// A stable icon export so tests referencing icons don't import lucide directly.
export const FALLBACK_ICON: LucideIcon = Plug;
