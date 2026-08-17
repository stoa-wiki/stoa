# Connect stoa to openclaw

Connect with a **Personal Access Token (PAT)** pasted as an `Authorization: Bearer` header. (OAuth browser sign-in also works once stoa's authorization server is enabled — the in-app /connect gallery walks you through it.)

## Before you start
You need:
- **Your stoa host URL** — the address you open stoa at (your deployment's public URL; self-hosted: your instance's URL), plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`.
- **A token** — mint one in stoa → **Settings → Access tokens**. Pick **write** scope if you'll add documents; **read** is enough for asking.

## Steps

`~/.openclaw/openclaw.json`:

```json
{
  "mcp": {
    "servers": {
      "stoa": {
        "transport": "streamable-http",
        "url": "https://YOUR-STOA-HOST/mcp",
        "headers": {
          "Authorization": "Bearer <YOUR-STOA-PAT>"
        }
      }
    }
  }
}
```

## Good to know
- openclaw's transport key is `transport` (not `type`); omitting it defaults to the DEPRECATED sse — the config shown here sets `"transport": "streamable-http"` for you.
- This config lives under the nested `mcp.servers` key in `~/.openclaw/openclaw.json`. Prefer the CLI, which writes it for you: `openclaw mcp add --url <your-stoa-host>/mcp --transport streamable-http --header 'Authorization=Bearer <YOUR-STOA-PAT>'`.
- A static `Authorization` header and `auth: "oauth"` are MUTUALLY EXCLUSIVE per server — openclaw IGNORES a static header when `auth: "oauth"` is set. Use ONE: the PAT header shown here, OR OAuth (`openclaw mcp login`), not both.

## Verify it connected
Ask openclaw to list your stoa brains, or list its tools — you should see the 5 `stoa_` tools
(`stoa_ask`, `stoa_list_brains`, …). Then ask a question you know the answer to; a cited answer means
you're wired up.

## Get the most out of stoa
Install the stoa skill (`stoa.skill.md`) if openclaw supports agentskills.io skills — it teaches openclaw
to cite sources, never self-extract files, and treat staged writes correctly. Otherwise, the same guidance
is in the skill file for you to read.
