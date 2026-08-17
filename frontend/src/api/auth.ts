import { request } from "./client";

// `group_sharing` is a deployment CAPABILITY flag: true only when a configured OIDC provider declares
// a groups claim (group capture is opt-in server-side). The sharing UI reads it to decide whether to
// render the "Share with a group" section, so a no-groups self-hoster never sees a confusing control.
export interface AuthConfig { auth_enabled: boolean; mode: string; group_sharing: boolean; }
export interface TokenRow { id: string; name: string; last4: string; scope: string; created_at: string; }

export function getAuthConfig(): Promise<AuthConfig> {
  return request<AuthConfig>("/auth/config", { method: "GET" });
}
export function getMe(): Promise<{ email: string; is_owner: boolean; source: string }> {
  return request("/auth/me", { method: "GET" });
}
export function listTokens(): Promise<TokenRow[]> {
  return request<TokenRow[]>("/auth/tokens", { method: "GET" });
}
export function createToken(name: string, scope: string, brainScope: string | null = null,
    expiresInDays: number | null = null):
    Promise<{ id: string; token: string; last4: string; scope: string }> {
  return request("/auth/tokens", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, scope, brain_scope: brainScope, expires_in_days: expiresInDays }) });
}
export function revokeToken(id: string): Promise<{ ok: boolean }> {
  return request(`/auth/tokens/${id}`, { method: "DELETE" });
}
export function renameToken(id: string, name: string): Promise<TokenRow> {
  return request<TokenRow>(`/auth/tokens/${id}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }),
  });
}
// A share row. `display_name`/`email` are the human-readable tag the UI shows instead of the raw
// UUID (both may be "" for a pending invite that hasn't logged in yet — the UI falls back).
export interface Grant { identity_id: string; role: string; display_name: string; email: string; }
export function listGrants(brainId: string): Promise<Grant[]> {
  return request(`/auth/brains/${brainId}/grants`, { method: "GET" });
}
export function addGrant(brainId: string, email: string, role: string): Promise<{ ok: boolean }> {
  return request(`/auth/brains/${brainId}/grants`, { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, role }) });
}
export function removeGrant(brainId: string, identityId: string): Promise<{ ok: boolean }> {
  return request(`/auth/brains/${brainId}/grants/${identityId}`, { method: "DELETE" });
}

// A group share row: a share to an IdP/SSO GROUP NAME (e.g. an LDAP/SSO group like
// `partner-org`) instead of an individual. Any member of the group inherits `role` on the brain;
// membership is read from their login token, so it refreshes when they next sign in (and leaving the
// group removes access). Listing is visible to any write-collaborator (GET requires write); adding
// and removing are OWNER-only server-side (a non-owner → 403), so the UI gates those affordances.
export interface GroupGrant { group_name: string; role: string; }
export function listGroupGrants(brainId: string): Promise<GroupGrant[]> {
  return request(`/auth/brains/${brainId}/group-grants`, { method: "GET" });
}
export function addGroupGrant(brainId: string, groupName: string, role: string): Promise<{ ok: boolean }> {
  return request(`/auth/brains/${brainId}/group-grants`, { method: "POST",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify({ group_name: groupName, role }) });
}
// group_name is a path segment here, so it MUST be URL-encoded (an IdP group label can contain
// spaces or other reserved chars — mirrors disconnectApp()'s encodeURIComponent on the id).
export function removeGroupGrant(brainId: string, groupName: string): Promise<{ ok: boolean }> {
  return request(`/auth/brains/${brainId}/group-grants/${encodeURIComponent(groupName)}`, { method: "DELETE" });
}
