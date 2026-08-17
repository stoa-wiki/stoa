import { Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/layout/AppShell";
import { Home } from "./views/Home";
import { BrainWorkspace } from "./views/BrainWorkspace";
import { SourceView } from "./views/SourceView";
import { BrainIngestRedirect } from "./views/BrainIngestRedirect";
import { ConsentView } from "./views/ConsentView";
import { ConnectGallery } from "./connect/ConnectGallery";
import { DEFAULT_ROUTE } from "./components/layout/nav";

export default function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        {/* Chat-first Home is the landing (was /brains BrainBrowser). */}
        <Route index element={<Home />} />
        {/* /brains still lands on Home — the brain list lives there now. */}
        <Route path="/brains" element={<Navigate to="/" replace />} />
        {/* The brain workspace — 4-tab shell (?tab=interact|ingest|wiki|settings). */}
        <Route path="/brains/:id" element={<BrainWorkspace />} />
        {/* MCP remote-ingest magic link — /brains/:id/ingest → the workspace's Ingest tab. */}
        <Route path="/brains/:id/ingest" element={<BrainIngestRedirect />} />
        {/* Deep-link target — where a "view in stoa" `stoa_url` lands (source + #passage-{n}). */}
        <Route path="/brains/:id/sources/:sourceId" element={<SourceView />} />
        {/* Wiki concept deep-link — resolves to the workspace (Wiki tab); a later task reads
            :conceptId to open the concept detail. Here it just guarantees the route never 404s. */}
        <Route path="/brains/:id/wiki/concepts/:conceptId" element={<BrainWorkspace />} />
        <Route path="/connect" element={<ConnectGallery />} />
        {/* OAuth consent lives inside AppShell so an un-authed hit rides the 401→login bounce. */}
        <Route path="/oauth/consent/:rid" element={<ConsentView />} />
        <Route path="*" element={<Navigate to={DEFAULT_ROUTE} replace />} />
      </Route>
    </Routes>
  );
}
