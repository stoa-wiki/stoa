// Derived connection paths for the guided wizard — a pure enumeration of what EXISTS for a client,
// with NO second source of truth: everything is computed from the client's existing registry fields
// (install / authMethods / reachability / stdio). The resolver decides which path to
// RECOMMEND per stoa-origin; connectionPaths only lists what's possible.
import type { ClientEntry, InstallMethod } from "./types";

export type ConnectionPath =
  | { kind: "remote"; reachability: "any" | "public-only"; methods: InstallMethod[]; needsPat: boolean }
  | { kind: "local-stdio"; command: string; args: string[] };

/**
 * Enumerate the connection paths a client supports, lower-friction FIRST:
 * - **local-stdio** exists iff `client.stdio` is set (a local `stoa mcp` subprocess — no token,
 *   no public URL). Listed first: it's the least-friction path when both exist.
 * - **remote** exists iff the client has any non-stdio install method (config-file / cli-command /
 *   deeplink / ui-steps). It carries the client's `reachability`, the remote `install` methods, and
 *   `needsPat` = whether a RENDERED method actually consumes a PAT (see `remoteNeedsPat`).
 */
export function connectionPaths(client: ClientEntry): ConnectionPath[] {
  const paths: ConnectionPath[] = [];
  if (client.stdio) {
    paths.push({ kind: "local-stdio", command: client.stdio.command, args: client.stdio.args });
  }
  if (client.install.length > 0) {
    paths.push({
      kind: "remote",
      reachability: client.reachability,
      methods: client.install,
      needsPat: remoteNeedsPat(client.install),
    });
  }
  return paths;
}

/**
 * Does this set of rendered remote install methods actually CONSUME a PAT? — the correctness core for
 * the wizard's token control. `authMethods` says what a client *can* authenticate with, but the
 * control must reflect what the *rendered* methods have a field for a token to land in:
 * - `config-file` / `cli-command` embed `Bearer {{pat}}` (the token lands in a file/command) ⇒ needs a PAT.
 * - `ui-steps` with `needsToken: true` (a header/PAT client — Amazon Quick — whose steps tell the user
 *   to paste a minted `Authorization: Bearer <PAT>` header) ⇒ needs a PAT: the inline mint saves the
 *   user a trip to Settings, and the copy row is the reliable place to grab the token they paste.
 * - a plain `ui-steps` (OAuth browser consent — ChatGPT/Claude.ai) / `deeplink` (tokenless by
 *   invariant) have nowhere to paste one ⇒ no PAT (a mint control would contradict the on-screen flow).
 *
 * The `needsToken` signal is EXPLICIT (declared on the install, see `UiStepsInstall`), not inferred
 * from authMethods — so the two kinds of ui-steps client are distinguished honestly rather than by a
 * fragile heuristic. With it, the wizard's `needsPat` agrees with the classic dialog's
 * `authMethods[0] === "pat"` gate for every current client (amazon-quick was the only divergence, and
 * its header/PAT Remote form makes both `true` now).
 */
function remoteNeedsPat(methods: InstallMethod[]): boolean {
  return methods.some(
    (m) => m.kind === "config-file" || m.kind === "cli-command" || (m.kind === "ui-steps" && m.needsToken === true),
  );
}
