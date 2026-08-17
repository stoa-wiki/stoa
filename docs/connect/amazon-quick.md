# Connect stoa to Amazon Quick

Connect with a **Personal Access Token (PAT)** pasted as an `Authorization: Bearer` header. (OAuth browser sign-in also works once stoa's authorization server is enabled — the in-app /connect gallery walks you through it.)

> ⚠️ This client connects from the vendor's cloud, so your stoa must be reachable at a **public HTTPS URL** (not localhost).

## Before you start
You need:
- **Your stoa host URL** — the address you open stoa at, plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`. Because this client connects from the vendor's cloud, stoa must be reachable at a **public HTTPS URL** (not localhost).
- **A token** — mint one in stoa → **Settings → Access tokens**. Pick **write** scope if you'll add documents; **read** is enough for asking.

## Steps

1. Open Capabilities → add a Model Context Protocol connection → choose the **Remote** tab ("connect to a remote MCP over HTTP").
2. Name it (e.g. "stoa") and set **URL** to your public stoa MCP endpoint (your stoa host + `/mcp`).
3. Under **Headers**, click **+ Add header** → name `Authorization`, value `Bearer <YOUR-STOA-PAT>`. Mint the PAT in stoa → Settings → Access tokens (write scope if you'll add documents; read is enough to ask).
4. Save. NOTE: pasting only the URL with no Authorization header returns **401 Unauthorized** — the header IS the auth on this surface.

## Good to know
- Quick's Remote-MCP dialog authenticates via a **static header**, not a browser consent — add `Authorization: Bearer <PAT>` under Headers. (stoa also supports OAuth, but Quick's Remote form here connects by header/PAT.)
- Quick does NOT poll for schema changes — refresh / re-add the connection after stoa's tools change.

## Verify it connected
Ask Amazon Quick to list your stoa brains, or list its tools — you should see the 5 `stoa_` tools
(`stoa_ask`, `stoa_list_brains`, …). Then ask a question you know the answer to; a cited answer means
you're wired up.

## Get the most out of stoa
Install the stoa skill (`stoa.skill.md`) if Amazon Quick supports agentskills.io skills — it teaches Amazon Quick
to cite sources, never self-extract files, and treat staged writes correctly. Otherwise, the same guidance
is in the skill file for you to read.
