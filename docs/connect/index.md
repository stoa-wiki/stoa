# Connect stoa to your tools

stoa speaks the Model Context Protocol (MCP), so it plugs into the agent clients you already use.
Pick yours:

- [Claude Code](./claude-code.md) — cli
- [Cursor](./cursor.md) — editor
- [VS Code / Copilot](./vscode.md) — editor
- [Windsurf](./windsurf.md) — editor
- [Kiro](./kiro.md) — editor
- [openclaw](./openclaw.md) — agent
- [hermes](./hermes.md) — agent
- [Amazon Quick](./amazon-quick.md) — chat-client
- [ChatGPT](./chatgpt.md) — chat-client
- [Claude.ai (web)](./claude-ai.md) — chat-client

Every client connects to the same stoa MCP endpoint (`https://YOUR-STOA-HOST/mcp` — the gallery in the app fills in
your real URL + a fresh token). Two auth styles: paste-a-token clients use an `Authorization: Bearer`
header; OAuth-only clients (ChatGPT, Claude.ai) sign in through the browser.
