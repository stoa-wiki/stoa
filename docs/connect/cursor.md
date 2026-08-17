# Connect stoa to Cursor

Connect with a **Personal Access Token (PAT)** pasted as an `Authorization: Bearer` header. (OAuth browser sign-in also works once stoa's authorization server is enabled — the in-app /connect gallery walks you through it.)

## Before you start
You need:
- **Your stoa host URL** — the address you open stoa at (your deployment's public URL; self-hosted: your instance's URL), plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`.
- **A token** — mint one in stoa → **Settings → Access tokens**. Pick **write** scope if you'll add documents; **read** is enough for asking.

## Steps

One-click: `cursor://anysphere.cursor-deeplink/mcp/install?name=stoa&config=eyJ0eXBlIjoiaHR0cCIsInVybCI6Imh0dHBzOi8vWU9VUi1TVE9BLUhPU1QvbWNwIn0=`

(then paste your token when the client asks — it is never placed in the link).

`.cursor/mcp.json`:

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
- A hand-written `.cursor/mcp.json` is just `url` + `headers` (no `type` field); the one-click deeplink's encoded config includes `type: "http"` — both are valid ways to reach the same endpoint.
- The one-click link in Steps is illustrative (it carries `YOUR-STOA-HOST`). For a working link with your real host, use the **Add to Cursor** button in stoa's in-app /connect gallery — or just paste the `.cursor/mcp.json` config shown here.

## Verify it connected
Ask Cursor to list your stoa brains, or list its tools — you should see the 5 `stoa_` tools
(`stoa_ask`, `stoa_list_brains`, …). Then ask a question you know the answer to; a cited answer means
you're wired up.

## Get the most out of stoa
Install the stoa skill (`stoa.skill.md`) if Cursor supports agentskills.io skills — it teaches Cursor
to cite sources, never self-extract files, and treat staged writes correctly. Otherwise, the same guidance
is in the skill file for you to read.
