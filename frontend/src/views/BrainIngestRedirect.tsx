import { Navigate, useParams } from "react-router-dom";

/**
 * The MCP remote-ingest magic link points at `/brains/:id/ingest`. The new IA folds ingest
 * into the brain workspace's Ingest tab, so this route just canonicalises the deep link to
 * `/brains/:id?tab=ingest` (replace, so Back returns to wherever the user came from, not a loop).
 * The 401→login return-to still works: the API layer captures the original path on the first
 * (unauthenticated) fetch inside the workspace, so a logged-out click lands back here after login.
 */
export function BrainIngestRedirect() {
  const { id } = useParams<{ id: string }>();
  if (!id) return <Navigate to="/" replace />;
  return <Navigate to={`/brains/${id}?tab=ingest`} replace />;
}
