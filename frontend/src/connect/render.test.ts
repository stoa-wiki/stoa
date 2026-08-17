import { describe, expect, it } from "vitest";
import {
  renderCliCommand, renderConfigFile, renderDeeplink, decodeDeeplinkConfig, renderStdioConfig,
} from "./render";
import type { ConfigFileInstall, DeeplinkInstall } from "./types";

const URL_ = "https://demo.example.com/mcp";
const PAT = "stoa_pat_abc123";

describe("renderConfigFile", () => {
  it("reshapes to Cursor's typeless url+headers mcpServers shape", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: ".cursor/mcp.json", format: "json",
      wrapperKey: "mcpServers", urlField: "url", transportTag: null };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });
    const parsed = JSON.parse(out);
    expect(parsed.mcpServers.stoa.url).toBe(URL_);
    expect(parsed.mcpServers.stoa.headers.Authorization).toBe(`Bearer ${PAT}`);
    expect(parsed.mcpServers.stoa.type).toBeUndefined();   // Cursor omits type
  });

  it("uses the servers key + type:http for VS Code", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: ".vscode/mcp.json", format: "json",
      wrapperKey: "servers", urlField: "url", transportTag: "http" };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });
    const parsed = JSON.parse(out);
    expect(parsed.servers.stoa.type).toBe("http");
    expect(parsed.mcpServers).toBeUndefined();
  });

  it("VS Code with secretInput emits an inputs prompt + ${input:stoa-pat}, never the raw token", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: ".vscode/mcp.json", format: "json",
      wrapperKey: "servers", urlField: "url", transportTag: "http", secretInput: true };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });
    const parsed = JSON.parse(out);
    // The inputs prompt collects the PAT at connect time (not committed to the file).
    expect(Array.isArray(parsed.inputs)).toBe(true);
    expect(parsed.inputs[0].id).toBe("stoa-pat");
    expect(parsed.inputs[0].type).toBe("promptString");
    expect(parsed.inputs[0].password).toBe(true);
    // The header references the input, NOT a hardcoded secret (the file is commonly committed).
    expect(parsed.servers.stoa.headers.Authorization).toBe("Bearer ${input:stoa-pat}");
    expect(parsed.servers.stoa.type).toBe("http");
    expect(out).not.toContain(PAT);   // the raw token never lands in a committed .vscode/mcp.json
  });

  it("uses serverUrl for Windsurf", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: "x", format: "json",
      wrapperKey: "mcpServers", urlField: "serverUrl", transportTag: null };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });
    expect(JSON.parse(out).mcpServers.stoa.serverUrl).toBe(URL_);
  });

  it("emits YAML with mcp_servers for hermes", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: "~/.hermes/config.yaml", format: "yaml",
      wrapperKey: "mcp_servers", urlField: "url", transportTag: null };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });
    expect(out).toContain("mcp_servers:");
    expect(out).toContain(URL_);
    expect(out).toContain(`Bearer ${PAT}`);
  });

  it("openclaw emits the transport KEY (not type) so it doesn't fall into the deprecated-sse trap", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: "x", format: "json",
      wrapperKey: "mcpServers", urlField: "url", transportTag: "streamable-http", transportKey: "transport" };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });
    const parsed = JSON.parse(out);
    expect(parsed.mcpServers.stoa.transport).toBe("streamable-http");
    expect(parsed.mcpServers.stoa.type).toBeUndefined();   // openclaw's key is `transport`, not `type`
  });

  it("defaults the transport key to `type` when transportKey is unset (VS Code / Claude Code)", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: "x", format: "json",
      wrapperKey: "mcpServers", urlField: "url", transportTag: "http" };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });
    const parsed = JSON.parse(out);
    expect(parsed.mcpServers.stoa.type).toBe("http");
    expect(parsed.mcpServers.stoa.transport).toBeUndefined();
  });

  it("nests under mcp.servers for openclaw's native config shape (dotted wrapperKey → { mcp: { servers: … } })", () => {
    // openclaw's native ~/.openclaw/openclaw.json uses a NESTED top-level `mcp` key containing
    // `servers` — NOT the flat `mcpServers` of the plugin-bundle surface. A dotted wrapperKey
    // ("mcp.servers") must build that nested object.
    const inst: ConfigFileInstall = { kind: "config-file", path: "~/.openclaw/openclaw.json", format: "json",
      wrapperKey: "mcp.servers", urlField: "url", transportTag: "streamable-http", transportKey: "transport" };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });
    const parsed = JSON.parse(out);
    expect(parsed.mcp.servers.stoa.transport).toBe("streamable-http");
    expect(parsed.mcp.servers.stoa.url).toBe(URL_);
    expect(parsed.mcp.servers.stoa.headers.Authorization).toBe(`Bearer ${PAT}`);
    // The flat shape must NOT leak — no top-level mcpServers/servers keys.
    expect(parsed.mcpServers).toBeUndefined();
    expect(parsed.servers).toBeUndefined();
    // The nested value itself has no stray `type` (openclaw's key is `transport`).
    expect(parsed.mcp.servers.stoa.type).toBeUndefined();
  });

  it("flat clients are UNCHANGED by the dotted-key support (cursor mcpServers / vscode servers / windsurf serverUrl)", () => {
    // Regression: a flat wrapperKey (no dot) must still land at the top level, byte-identical.
    const cursor: ConfigFileInstall = { kind: "config-file", path: ".cursor/mcp.json", format: "json",
      wrapperKey: "mcpServers", urlField: "url", transportTag: null };
    const cursorParsed = JSON.parse(renderConfigFile(cursor, { name: "stoa", url: URL_, pat: PAT }));
    expect(cursorParsed.mcpServers.stoa.url).toBe(URL_);
    expect(cursorParsed.mcp).toBeUndefined();   // no accidental nesting

    const vscode: ConfigFileInstall = { kind: "config-file", path: ".vscode/mcp.json", format: "json",
      wrapperKey: "servers", urlField: "url", transportTag: "http" };
    const vscodeParsed = JSON.parse(renderConfigFile(vscode, { name: "stoa", url: URL_, pat: PAT }));
    expect(vscodeParsed.servers.stoa.type).toBe("http");
    expect(vscodeParsed.mcp).toBeUndefined();

    const windsurf: ConfigFileInstall = { kind: "config-file", path: "x", format: "json",
      wrapperKey: "mcpServers", urlField: "serverUrl", transportTag: null };
    const windsurfParsed = JSON.parse(renderConfigFile(windsurf, { name: "stoa", url: URL_, pat: PAT }));
    expect(windsurfParsed.mcpServers.stoa.serverUrl).toBe(URL_);
    expect(windsurfParsed.mcp).toBeUndefined();
  });
});

describe("tokenless rendering — a none-mode (no-auth) stoa needs NO Authorization header", () => {
  it("renderConfigFile omits the headers block entirely when tokenless (JSON)", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: ".cursor/mcp.json", format: "json",
      wrapperKey: "mcpServers", urlField: "url", transportTag: null };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT }, { tokenless: true });
    const parsed = JSON.parse(out);
    expect(parsed.mcpServers.stoa.url).toBe(URL_);
    // No auth header at all — a none-mode /mcp resolves the implicit owner without a bearer.
    expect(parsed.mcpServers.stoa.headers).toBeUndefined();
    expect(out).not.toContain("Bearer");
    expect(out).not.toContain(PAT);
  });

  it("renderConfigFile tokenless drops VS Code's inputs prompt + header (no secret to collect)", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: ".vscode/mcp.json", format: "json",
      wrapperKey: "servers", urlField: "url", transportTag: "http", secretInput: true };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT }, { tokenless: true });
    const parsed = JSON.parse(out);
    expect(parsed.inputs).toBeUndefined();          // no PAT prompt when no auth is needed
    expect(parsed.servers.stoa.headers).toBeUndefined();
    expect(parsed.servers.stoa.type).toBe("http");  // transport still emitted — only auth is dropped
    expect(out).not.toContain("stoa-pat");
  });

  it("renderConfigFile tokenless omits headers in YAML too (hermes)", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: "~/.hermes/config.yaml", format: "yaml",
      wrapperKey: "mcp_servers", urlField: "url", transportTag: null };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT }, { tokenless: true });
    expect(out).toContain("mcp_servers:");
    expect(out).toContain(URL_);
    expect(out).not.toContain("Bearer");
    expect(out).not.toContain("headers:");
  });

  it("renderConfigFile still embeds the Bearer header by default (auth ON — unchanged)", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: ".cursor/mcp.json", format: "json",
      wrapperKey: "mcpServers", urlField: "url", transportTag: null };
    const out = renderConfigFile(inst, { name: "stoa", url: URL_, pat: PAT });   // no opts → auth on
    expect(JSON.parse(out).mcpServers.stoa.headers.Authorization).toBe(`Bearer ${PAT}`);
  });

  it("renderCliCommand strips the --header auth clause when tokenless", () => {
    const out = renderCliCommand(
      `claude mcp add --transport http stoa {{url}} --header "Authorization: Bearer {{pat}}"`,
      { url: URL_, pat: PAT }, { tokenless: true });
    expect(out).toBe(`claude mcp add --transport http stoa ${URL_}`);
    expect(out).not.toContain("Bearer");
    expect(out).not.toContain("--header");
    expect(out).not.toContain(PAT);
  });

  it("renderCliCommand keeps the header by default (auth ON — unchanged)", () => {
    const out = renderCliCommand(
      `claude mcp add --transport http stoa {{url}} --header "Authorization: Bearer {{pat}}"`,
      { url: URL_, pat: PAT });
    expect(out).toContain(`--header "Authorization: Bearer ${PAT}"`);
  });
});

describe("renderStdioConfig — the copy-and-go LOCAL stdio snippet (tokenless, no url)", () => {
  const STDIO = { command: "stoa", args: ["mcp"] };

  it("borrows a JSON config-file's wrapperKey to emit { mcpServers: { stoa: { command, args } } }", () => {
    // Claude Code's config-file uses wrapperKey "mcpServers".
    const inst: ConfigFileInstall = { kind: "config-file", path: ".mcp.json", format: "json",
      wrapperKey: "mcpServers", urlField: "url", transportTag: "http" };
    const out = renderStdioConfig(STDIO, inst);
    const parsed = JSON.parse(out);
    expect(parsed.mcpServers.stoa.command).toBe("stoa");
    expect(parsed.mcpServers.stoa.args).toEqual(["mcp"]);
    // stdio is tokenless machine-trust: NO url, NO headers/token, NO transport tag.
    expect(parsed.mcpServers.stoa.url).toBeUndefined();
    expect(parsed.mcpServers.stoa.headers).toBeUndefined();
    expect(out).not.toContain("Bearer");
    expect(out).not.toContain("/mcp");
  });

  it("respects a client's own wrapperKey (VS Code's `servers`)", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: ".vscode/mcp.json", format: "json",
      wrapperKey: "servers", urlField: "url", transportTag: "http", secretInput: true };
    const out = renderStdioConfig(STDIO, inst);
    const parsed = JSON.parse(out);
    expect(parsed.servers.stoa.command).toBe("stoa");
    expect(parsed.servers.stoa.args).toEqual(["mcp"]);
    // secretInput is a REMOTE-only concern (a PAT header); stdio never emits an inputs prompt.
    expect(parsed.inputs).toBeUndefined();
  });

  it("emits YAML (hermes' shape) when the borrowed config-file is YAML", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: "~/.hermes/config.yaml", format: "yaml",
      wrapperKey: "mcp_servers", urlField: "url", transportTag: null };
    const out = renderStdioConfig(STDIO, inst);
    expect(out).toContain("mcp_servers:");
    expect(out).toContain("command: \"stoa\"");
    expect(out).toContain("mcp");
    expect(out).not.toContain("Bearer");
    expect(out).not.toContain("url:");
  });

  it("multi-arg commands round-trip in the args array", () => {
    const inst: ConfigFileInstall = { kind: "config-file", path: "x", format: "json",
      wrapperKey: "mcpServers", urlField: "url", transportTag: null };
    const out = renderStdioConfig({ command: "uvx", args: ["stoa-mcp", "--flag"] }, inst);
    expect(JSON.parse(out).mcpServers.stoa.args).toEqual(["stoa-mcp", "--flag"]);
  });

  it("nests the stdio snippet under mcp.servers for openclaw's native config (dotted wrapperKey)", () => {
    // openclaw runs stoa locally via `stoa mcp`, and its native stdio server config lives under the
    // SAME nested mcp.servers key as the remote one — so the stdio snippet must nest too.
    const inst: ConfigFileInstall = { kind: "config-file", path: "~/.openclaw/openclaw.json", format: "json",
      wrapperKey: "mcp.servers", urlField: "url", transportTag: "streamable-http", transportKey: "transport" };
    const out = renderStdioConfig(STDIO, inst);
    const parsed = JSON.parse(out);
    expect(parsed.mcp.servers.stoa.command).toBe("stoa");
    expect(parsed.mcp.servers.stoa.args).toEqual(["mcp"]);
    // stdio is tokenless machine-trust: NO url, NO headers/token, NO transport tag; no flat leak.
    expect(parsed.mcp.servers.stoa.url).toBeUndefined();
    expect(parsed.mcp.servers.stoa.headers).toBeUndefined();
    expect(parsed.mcpServers).toBeUndefined();
    expect(out).not.toContain("Bearer");
    expect(out).not.toContain("/mcp");
  });
});

describe("renderCliCommand", () => {
  it("substitutes url + pat into the claude mcp add template", () => {
    const out = renderCliCommand(
      `claude mcp add --transport http stoa {{url}} --header "Authorization: Bearer {{pat}}"`,
      { url: URL_, pat: PAT });
    expect(out).toBe(
      `claude mcp add --transport http stoa ${URL_} --header "Authorization: Bearer ${PAT}"`);
    expect(out).not.toContain("{{");
  });
});

describe("renderDeeplink — token NEVER embedded (security invariant)", () => {
  it("Cursor base64 deeplink round-trips WITHOUT the token", () => {
    const inst: DeeplinkInstall = { kind: "deeplink", scheme: "cursor", encode: "base64" };
    const link = renderDeeplink(inst, { name: "stoa", url: URL_ });   // note: no pat passed
    expect(link.startsWith("cursor://anysphere.cursor-deeplink/mcp/install?")).toBe(true);
    const cfg = decodeDeeplinkConfig(link, "base64");
    expect(cfg.url).toBe(URL_);
    expect(JSON.stringify(cfg)).not.toContain("stoa_pat");   // the PAT must not ride in a URL
    expect(JSON.stringify(cfg).toLowerCase()).not.toContain("authorization");
  });

  it("Cursor deeplink base64 is URL-safe (no + or /) for the {type,url} payload", () => {
    const inst: DeeplinkInstall = { kind: "deeplink", scheme: "cursor", encode: "base64" };
    const link = renderDeeplink(inst, { name: "stoa", url: URL_ });
    const b64 = new URL(link.replace(/^cursor:\/\//, "https://cursor.invalid/"))
      .searchParams.get("config") ?? "";
    expect(b64).not.toMatch(/[+/]/);   // raw standard base64 stays URL-safe at this payload shape
  });

  it("VS Code url-encoded deeplink round-trips WITHOUT the token", () => {
    const inst: DeeplinkInstall = { kind: "deeplink", scheme: "vscode", encode: "urlencode" };
    const link = renderDeeplink(inst, { name: "stoa", url: URL_ });
    expect(link.startsWith("https://insiders.vscode.dev/redirect/mcp/install?")).toBe(true);
    const cfg = decodeDeeplinkConfig(link, "urlencode");
    expect(cfg.url).toBe(URL_);
    expect(JSON.stringify(cfg)).not.toContain("stoa_pat");
  });

  it("Kiro url-encoded deeplink round-trips WITHOUT the token AND WITHOUT a type field", () => {
    const inst: DeeplinkInstall = { kind: "deeplink", scheme: "kiro", encode: "urlencode" };
    const link = renderDeeplink(inst, { name: "stoa", url: URL_ });   // note: no pat passed
    expect(link.startsWith("https://kiro.dev/launch/mcp/add?")).toBe(true);
    const cfg = decodeDeeplinkConfig(link, "urlencode");
    expect(cfg.url).toBe(URL_);
    // Kiro infers "remote" from `url` alone — a `type` field is invalid/confusing, so it must be absent.
    expect(cfg.type).toBeUndefined();
    // Tokenless invariant: the PAT must never ride in a deeplink URL.
    expect(JSON.stringify(cfg)).not.toContain("stoa_pat");
    expect(JSON.stringify(cfg).toLowerCase()).not.toContain("authorization");
  });

  it("cursor + vscode deeplinks STILL carry type:http (Kiro's url-only config didn't regress them)", () => {
    const cursorCfg = decodeDeeplinkConfig(
      renderDeeplink({ kind: "deeplink", scheme: "cursor", encode: "base64" }, { name: "stoa", url: URL_ }),
      "base64");
    expect(cursorCfg.type).toBe("http");
    const vscodeCfg = decodeDeeplinkConfig(
      renderDeeplink({ kind: "deeplink", scheme: "vscode", encode: "urlencode" }, { name: "stoa", url: URL_ }),
      "urlencode");
    expect(vscodeCfg.type).toBe("http");
  });
});
