# Connect stoa to VS Code / Copilot

Connect with a **Personal Access Token (PAT)** pasted as an `Authorization: Bearer` header. (OAuth browser sign-in also works once stoa's authorization server is enabled — the in-app /connect gallery walks you through it.)

## Before you start
You need:
- **Your stoa host URL** — the address you open stoa at (your deployment's public URL; self-hosted: your instance's URL), plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`.
- **A token** — mint one in stoa → **Settings → Access tokens**. Pick **write** scope if you'll add documents; **read** is enough for asking.

## Steps

One-click: `https://insiders.vscode.dev/redirect/mcp/install?name=stoa&config=%7B%22type%22%3A%22http%22%2C%22url%22%3A%22https%3A%2F%2FYOUR-STOA-HOST%2Fmcp%22%7D`

(then paste your token when the client asks — it is never placed in the link).

`.vscode/mcp.json`:

```json
{
  "inputs": [
    {
      "id": "stoa-pat",
      "type": "promptString",
      "description": "stoa Personal Access Token",
      "password": true
    }
  ],
  "servers": {
    "stoa": {
      "type": "http",
      "url": "https://YOUR-STOA-HOST/mcp",
      "headers": {
        "Authorization": "Bearer ${input:stoa-pat}"
      }
    }
  }
}
```

## Good to know
- Uses the `servers` key (not `mcpServers`).
- `.vscode/mcp.json` is often committed, so the token goes through an `inputs` prompt (`${input:stoa-pat}`) — VS Code asks for it once and never writes it to the file. Don't hardcode the PAT here.
- The one-click link in Steps is illustrative (it carries `YOUR-STOA-HOST`). For a working link with your real host, use the **Add to VS Code** button in stoa's in-app /connect gallery — or just paste the `.vscode/mcp.json` config shown here.

## Verify it connected
Ask VS Code / Copilot to list your stoa brains, or list its tools — you should see the 5 `stoa_` tools
(`stoa_ask`, `stoa_list_brains`, …). Then ask a question you know the answer to; a cited answer means
you're wired up.

## Get the most out of stoa
Install the stoa skill (`stoa.skill.md`) if VS Code / Copilot supports agentskills.io skills — it teaches VS Code / Copilot
to cite sources, never self-extract files, and treat staged writes correctly. Otherwise, the same guidance
is in the skill file for you to read.
