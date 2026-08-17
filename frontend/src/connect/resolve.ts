// The PURE COMPATIBILITY RESOLVER for the guided connect wizard — the correctness
// core where "never show a dead path" is enforced. NO React, no DOM, no I/O: given a chosen client
// and the detected stoa-origin kind, it returns exactly what the wizard should show (skip Q3 / ask
// Q3 / render the incompatible fork). Exhaustively unit-tested in resolve.test.ts.
import type { ClientEntry } from "./types";
import { connectionPaths, type ConnectionPath } from "./paths";

// Where the USER'S stoa lives — detected silently from window.location.origin (isPrivateOrigin →
// "local"). This is the "where does stoa live" axis; the "where does the client run" axis is a known
// property of the product (encoded in the client's paths). Compatibility falls out of the two.
export type StoaOriginKind = "local" | "public";

export type Remedy =
  | { kind: "deploy-public"; label: string } // "Deploy stoa to a public URL" (link handled by the UI)
  | { kind: "pick-local-client"; label: string }; // "Pick an app that runs on your machine" (→ Q1 filtered to local-capable clients)

/**
 * Can this client connect to a stoa running LOCALLY? — the predicate behind the wizard's "pick an app
 * that runs on your machine" remedy. A client is local-capable iff it has any path viable on a
 * local stoa: a local-stdio path (`client.stdio`) OR a reachability-"any" remote path (a local editor
 * can hit localhost). A cloud-only client (no stdio + public-only remote) can't reach a localhost stoa,
 * so it's excluded — that's exactly the resolver's "incompatible on local" verdict, reused here so the
 * remedy filters to the same set the matrix already proves compatible.
 */
export function isLocalCapable(client: ClientEntry): boolean {
  return resolveConnect(client, "local").kind !== "incompatible";
}

export type ResolveResult =
  | { kind: "ready"; path: ConnectionPath } // exactly ONE viable path → skip the path question (Q3)
  | { kind: "choose-path"; paths: ConnectionPath[]; recommended: ConnectionPath } // >1 viable → wizard asks Q3
  | { kind: "incompatible"; reason: string; remedies: Remedy[] }; // ZERO viable → the fork/redirect card

/**
 * Is this connection path viable for a stoa running at `originKind`?
 *
 * - **local-stdio** is viable ONLY when the user's stoa is `"local"`. stdio means the client
 *   launches stoa as a local subprocess (`stoa mcp`) on the user's machine — the natural path when
 *   their stoa IS local. When their stoa is PUBLIC (a deployed instance), a local-stdio `stoa mcp`
 *   would spin up a SEPARATE local stoa, NOT connect to their deployed one — so it's not the path to
 *   their data. Hence: local-stdio viable iff originKind === "local". (This is the subtle rule.)
 * - **remote** viability depends on the path's `reachability`:
 *     - `"any"`        → viable for BOTH local and public stoa (a local editor can hit a localhost
 *                        URL or a public URL).
 *     - `"public-only"`→ viable ONLY when originKind === "public" (the client connects from the
 *                        vendor's cloud and cannot reach a localhost stoa — the ChatGPT/Claude.ai case).
 */
function isPathViable(path: ConnectionPath, originKind: StoaOriginKind): boolean {
  if (path.kind === "local-stdio") return originKind === "local";
  // remote
  return path.reachability === "any" || originKind === "public";
}

export function resolveConnect(client: ClientEntry, originKind: StoaOriginKind): ResolveResult {
  const viable = connectionPaths(client).filter((p) => isPathViable(p, originKind));

  // ZERO viable → incompatible. In practice this is a cloud client (only a public-only remote path,
  // no stdio) on a LOCAL stoa: the client connects from the vendor's cloud and can't reach localhost.
  // Never a dead end — offer BOTH remedies (deploy publicly OR pick a local app).
  if (viable.length === 0) {
    return {
      kind: "incompatible",
      reason: `${client.name} connects from its vendor's cloud, so it needs stoa at a public URL — yours is running locally right now.`,
      remedies: [
        { kind: "deploy-public", label: "Deploy stoa to a public URL" },
        { kind: "pick-local-client", label: "Pick an app that runs on your machine" },
      ],
    };
  }

  // Exactly ONE viable → ready; skip Q3.
  if (viable.length === 1) {
    return { kind: "ready", path: viable[0] };
  }

  // >1 viable → choose-path (render Q3). With the current data this only arises for a LOCAL client on
  // a LOCAL stoa, where BOTH a local-stdio path and a reachability-"any" remote path survive.
  // Recommendation (simple + documented):
  //   • Prefer local-stdio when present — no token, no public URL, lowest friction (the local-on-local
  //     case). This is the only >1-viable shape today.
  //   • Otherwise (multiple remote methods, none of which occurs with the current 10 clients) fall
  //     back to the first viable remote path — connectionPaths() lists lower-friction first.
  const recommended = viable.find((p) => p.kind === "local-stdio") ?? viable[0];
  return { kind: "choose-path", paths: viable, recommended };
}
