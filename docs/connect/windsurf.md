# Connect stoa to Windsurf

Connect with a **Personal Access Token (PAT)** pasted as an `Authorization: Bearer` header. (OAuth browser sign-in also works once stoa's authorization server is enabled — the in-app /connect gallery walks you through it.)

## Before you start
You need:
- **Your stoa host URL** — the address you open stoa at (your deployment's public URL; self-hosted: your instance's URL), plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`.
- **A token** — mint one in stoa → **Settings → Access tokens**. Pick **write** scope if you'll add documents; **read** is enough for asking.

## Steps

`~/.codeium/windsurf/mcp_config.json`:

```json
{
  "mcpServers": {
    "stoa": {
      "serverUrl": "https://YOUR-STOA-HOST/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR-STOA-PAT>"
      }
    }
  }
}
```

## Good to know
- The URL field is `serverUrl` (not `url`).
- 100-tool cap (stoa's 5 tools are well within it).

## Verify it connected
Ask Windsurf to list your stoa brains, or list its tools — you should see the 5 `stoa_` tools
(`stoa_ask`, `stoa_list_brains`, …). Then ask a question you know the answer to; a cited answer means
you're wired up.

## Get the most out of stoa
Install the stoa skill (`stoa.skill.md`) if Windsurf supports agentskills.io skills — it teaches Windsurf
to cite sources, never self-extract files, and treat staged writes correctly. Otherwise, the same guidance
is in the skill file for you to read.
