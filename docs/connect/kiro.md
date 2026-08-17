# Connect stoa to Kiro

Connect with a **Personal Access Token (PAT)** pasted as an `Authorization: Bearer` header. (OAuth browser sign-in also works once stoa's authorization server is enabled — the in-app /connect gallery walks you through it.)

## Before you start
You need:
- **Your stoa host URL** — the address you open stoa at (your deployment's public URL; self-hosted: your instance's URL), plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`.
- **A token** — mint one in stoa → **Settings → Access tokens**. Pick **write** scope if you'll add documents; **read** is enough for asking.

## Steps

One-click: `https://kiro.dev/launch/mcp/add?name=stoa&config=%7B%22url%22%3A%22https%3A%2F%2FYOUR-STOA-HOST%2Fmcp%22%7D`

(then paste your token when the client asks — it is never placed in the link).

`.kiro/settings/mcp.json`:

```json
{
  "mcpServers": {
    "stoa": {
      "url": "https://YOUR-STOA-HOST/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR-STOA-PAT>"
      }
    }
  }
}
```

## Good to know
- Kiro infers a remote server from the `url` field — there is no `type` field (don't add one).
- Enable MCP once in Kiro Settings (search "MCP"); config changes apply on save (no manual reload).
- The one-click 'Add to Kiro' link only works when stoa is on a public URL — Kiro's launch service rejects localhost/private hosts. For a local stoa, use the `.kiro/settings/mcp.json` config above (Kiro reaches localhost fine).

## Verify it connected
Ask Kiro to list your stoa brains, or list its tools — you should see the 5 `stoa_` tools
(`stoa_ask`, `stoa_list_brains`, …). Then ask a question you know the answer to; a cited answer means
you're wired up.

## Get the most out of stoa
Install the stoa skill (`stoa.skill.md`) if Kiro supports agentskills.io skills — it teaches Kiro
to cite sources, never self-extract files, and treat staged writes correctly. Otherwise, the same guidance
is in the skill file for you to read.
