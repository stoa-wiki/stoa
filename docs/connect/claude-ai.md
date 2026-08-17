# Connect stoa to Claude.ai (web)

Connect via **OAuth** — a browser sign-in/consent (stoa's authorization server). This client cannot accept a pasted token.

> ⚠️ This client connects from the vendor's cloud, so your stoa must be reachable at a **public HTTPS URL** (not localhost).

## Before you start
You need:
- **Your stoa host URL** — the address you open stoa at, plus the `/mcp` path, e.g. `https://<your-stoa-host>/mcp`. Because this client connects from the vendor's cloud, stoa must be reachable at a **public HTTPS URL** (not localhost).
- **No token to paste** — this client authorizes through the browser consent screen when you connect. Grant **write** access there if you'll add documents.

## Steps

1. Settings → Connectors → Add custom connector.
2. Paste your stoa MCP endpoint URL (your stoa host + /mcp) and click Add.
3. Complete the browser sign-in/consent (stoa's OAuth).

## Good to know
- Claude.ai (web) is OAuth-only — there's no field to paste a token, so use the browser consent.
- Claude.ai connects from Anthropic's cloud, so stoa needs a public URL (it can't reach localhost).

## Verify it connected
Ask Claude.ai (web) to list your stoa brains, or list its tools — you should see the 5 `stoa_` tools
(`stoa_ask`, `stoa_list_brains`, …). Then ask a question you know the answer to; a cited answer means
you're wired up.

## Get the most out of stoa
Install the stoa skill (`stoa.skill.md`) if Claude.ai (web) supports agentskills.io skills — it teaches Claude.ai (web)
to cite sources, never self-extract files, and treat staged writes correctly. Otherwise, the same guidance
is in the skill file for you to read.
