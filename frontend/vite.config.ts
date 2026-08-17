import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    // shadcn/ui imports from "@/..." — map it to ./src (ESM-safe, no __dirname).
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    proxy: {
      // dev: forward API calls to the backend. The backend now serves under /api (matches
      // the production single-origin image), so DON'T rewrite — /api/foo → :8000/api/foo.
      "/api": { target: "http://localhost:8000", changeOrigin: true },
      // dev: forward the MCP transport to the backend so split-dev behaves like the production
      // single-origin image. WHY: the /connect gallery/wizard injects window.location.origin as the
      // connect URL — viewed on :5173 that becomes http://localhost:5173/mcp. Without this proxy that
      // POST 404s (Vite only knew /api), so a user (or Claude Code / Kiro / ChatGPT) following the
      // gallery's OWN suggested URL couldn't connect locally. Proxying /mcp → :8000/mcp (NO rewrite,
      // matching the prod single-origin path) makes the suggested URL actually work in dev. MCP
      // Streamable-HTTP is POST + a GET/SSE stream; changeOrigin fixes the Host header and vite's
      // http-proxy streams the response (verified end-to-end with a real MCP client through :5173).
      "/mcp": { target: "http://localhost:8000", changeOrigin: true },
      // dev: forward the OAuth discovery well-knowns too, so the WHOLE connect flow (incl. a client
      // doing OAuth AS/RS discovery against :5173) works uniformly in split-dev. The backend serves
      // these at the origin root (/.well-known/oauth-authorization-server and
      // /.well-known/oauth-protected-resource/*); the frontend serves nothing under /.well-known, so
      // proxying the whole prefix is safe and future-proof (won't clobber any frontend route).
      "/.well-known": { target: "http://localhost:8000", changeOrigin: true },
    },
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
  },
});
