import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SettingsDrawer } from "./SettingsDrawer";
import * as settingsApi from "../../api/settings";
import * as authApi from "../../api/auth";
import * as instanceApi from "../../api/instance";
import { __resetCsrfCacheForTests } from "../../api/client";

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

const SETTINGS = {
  llm_provider: "bedrock", ollama_base_url: "http://localhost:11434", aws_region: "us-west-2",
  model_describe: "", model_extract: "", model_reconcile: "", model_chat: "", model_embed: "",
  openai_api_key_set: false, anthropic_api_key_set: false, google_api_key_set: false, bedrock_api_key_set: false,
};
const UNION = { describe: [], extract: [], reconcile: [],
  chat: [{ id: "bedrock/us.anthropic.claude-opus-4-8", label: "claude-opus-4-8", is_default: true, provider: "bedrock" }],
  embed: [{ id: "bedrock/amazon.titan-embed-text-v2:0", label: "titan-embed-text-v2:0", is_default: true, provider: "bedrock", dim: 1024 }],
  // Reranker stage: a None (off) sentinel + one hosted option so the picker can switch it on.
  reranker: [
    { id: "", label: "None (off)", is_default: true, provider: "" },
    { id: "bedrock/cohere.rerank-v3-5:0", label: "cohere.rerank-v3-5:0", is_default: false, provider: "bedrock" },
  ] };

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(settingsApi, "getSettings").mockResolvedValue(SETTINGS as never);
  vi.spyOn(settingsApi, "getCatalog").mockResolvedValue(UNION as never);
  // Confirm dialog gates Apply on a passing provider check — default it to OK.
  vi.spyOn(settingsApi, "validateProvider").mockResolvedValue(
    { ok: true, message: "Connected — reachable." } as never);
  // useMe (GET /auth/me) — default to a NON-owner so the owner-only boundary notice stays hidden;
  // owner-specific tests override this before rendering.
  vi.spyOn(authApi, "getMe").mockResolvedValue({ email: "", is_owner: false, source: "none" });
  // Hosting edition drives the instance-defaults gate (Seam B). Default self-hosted → the block shows
  // exactly as today (byte-identical); the managed test overrides this to hide it.
  vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue(
    { hosting_edition: "self-hosted", nav_links: [] } as never);
});

describe("SettingsDrawer", () => {
  it("shows the providers registry and the per-stage picker", async () => {
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    await waitFor(() => expect(screen.getByText(/configured providers/i)).toBeInTheDocument());
    expect(screen.getByText(/Bedrock/)).toBeInTheDocument();
    // a per-stage dropdown exists (chat)
    await waitFor(() => expect(screen.getByTestId("stage-chat")).toBeInTheDocument());
  });

  // --- owner-only, read-only approved-model-boundary indicator ---------------------------------
  it("shows the approved-model-boundary to an owner when a boundary is set", async () => {
    vi.spyOn(authApi, "getMe").mockResolvedValue({ email: "op@x.io", is_owner: true, source: "none" });
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(
      { ...SETTINGS, model_allowed_prefixes: ["bedrock/", "local/"] } as never);
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    expect(await screen.findByText(/only sends AI to/i)).toBeInTheDocument();
    expect(screen.getByText("bedrock/")).toBeInTheDocument();
    expect(screen.getByText("local/")).toBeInTheDocument();
    expect(screen.getByText(/change via redeploy/i)).toBeInTheDocument();
  });

  it("shows the calm 'no boundary set' line to an owner when the boundary is empty", async () => {
    vi.spyOn(authApi, "getMe").mockResolvedValue({ email: "op@x.io", is_owner: true, source: "none" });
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(
      { ...SETTINGS, model_allowed_prefixes: [] } as never);
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    expect(await screen.findByText(/no model boundary set/i)).toBeInTheDocument();
  });

  it("hides the boundary indicator entirely from a non-owner", async () => {
    // Non-owner (beforeEach default). Even if the backend somehow returned the field, the UI gates on
    // useMe().isOwner — an everyday/non-owner user must see nothing new.
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(
      { ...SETTINGS, model_allowed_prefixes: ["bedrock/"] } as never);
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    await waitFor(() => expect(screen.getByText(/configured providers/i)).toBeInTheDocument());
    expect(screen.queryByText(/only sends AI to/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/no model boundary set/i)).not.toBeInTheDocument();
  });

  // --- Seam B: the instance provider/model-defaults block is edition-gated -----------------------
  it("shows the instance provider/model defaults for a self-hosted edition (byte-identical)", async () => {
    // Default beforeEach edition is self-hosted → the whole instance-defaults block renders as today.
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    await waitFor(() => expect(screen.getByText(/configured providers/i)).toBeInTheDocument());
    expect(screen.getByText(/these are the instance defaults/i)).toBeInTheDocument();
    expect(screen.getByTestId("stage-chat")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^save$/i })).toBeInTheDocument();
  });

  it("HIDES the instance provider/model defaults under the managed edition", async () => {
    // Under a managed-hosted edition the signed-in user is not the instance owner, so these owner-only
    // writes (PUT /api/settings) would 403 and GET /settings shows the shared instance defaults, not
    // anything of theirs — so the whole instance-defaults block is hidden. Provider config lives elsewhere.

    // TEETH: first prove the instance-defaults block genuinely renders under a self-hosted edition — so
    // its ABSENCE below is the managed gate working, not the block having been removed entirely.
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue(
      { hosting_edition: "self-hosted", nav_links: [] } as never);
    const selfHosted = wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    expect(await screen.findByText(/these are the instance defaults/i)).toBeInTheDocument();
    expect(screen.getByTestId("stage-chat")).toBeInTheDocument();
    selfHosted.unmount();

    // Now under managed: the block is hidden.
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue(
      { hosting_edition: "managed", nav_links: [] } as never);
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    // The per-user "Setup walkthrough" re-opener still renders (it works for any signed-in user), proving
    // the drawer itself opened and only the instance-defaults block was hidden.
    expect(await screen.findByText(/setup walkthrough/i)).toBeInTheDocument();
    // Await the edition query resolving to managed (useHostingEdition falls back to self-hosted while
    // loading, like the LocationBadge, so the block is briefly shown then hidden) — then it is GONE.
    await waitFor(() =>
      expect(screen.queryByText(/these are the instance defaults/i)).not.toBeInTheDocument());
    expect(screen.queryByText(/configured providers/i)).not.toBeInTheDocument();
    expect(screen.queryByTestId("stage-chat")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^save$/i })).not.toBeInTheDocument();
  });

  it("Save opens the confirm dialog", async () => {
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    await waitFor(() => expect(screen.getByText(/configured providers/i)).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: /^save$/i }));
    expect(await screen.findByText(/apply model changes/i)).toBeInTheDocument();
  });

  it("changing only the instance reranker lists it in the confirm dialog (no silent change)", async () => {
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("stage-reranker")).toBeInTheDocument());

    // Switch the reranker on (instance default is off / "").
    await userEvent.click(screen.getByTestId("stage-reranker"));
    await userEvent.click(await screen.findByRole("option", { name: /cohere\.rerank-v3-5/ }));

    // Save → confirm dialog must surface the reranker change, not silently apply it.
    await userEvent.click(screen.getByRole("button", { name: /^save$/i }));
    const dialog = await screen.findByRole("dialog");
    expect(await screen.findByText(/apply model changes/i)).toBeInTheDocument();
    expect(within(dialog).getByText(/reranker/i)).toBeInTheDocument();
    expect(within(dialog).getByText(/None \(off\) → cohere\.rerank-v3-5/i)).toBeInTheDocument();
  });

  // --- RP-initiated logout: the button navigates to the IdP logout URL the server returns ---
  // The "Log out" button lives inside <AuthGate> (needs GET /api/auth/config → auth_enabled) next to
  // TokensPanel (GET /api/auth/tokens, /api/brains) and ConnectedAppsPanel (GET /api/oauth/connected-apps).
  // We route fetch by URL: auth/logout returns the logout_url under test, auth/csrf → an empty token
  // (so csrfHeaders() resolves), the list endpoints → [], everything else → {}.
  function routeFetch(logoutBody: unknown) {
    return vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      const ok = (json: unknown) =>
        Promise.resolve({ ok: true, status: 200, json: async () => json } as Response);
      if (url.includes("/auth/logout")) return ok(logoutBody);
      if (url.includes("/auth/config")) return ok({ auth_enabled: true, mode: "oidc" });
      if (url.includes("/auth/csrf")) return ok({ csrf: "" });
      if (url.includes("/auth/tokens")) return ok([]);
      if (url.includes("/oauth/connected-apps")) return ok([]);
      if (url.includes("/brains")) return ok([]);
      return ok({});
    });
  }

  it("logout navigates to the IdP logout_url when the server returns one", async () => {
    __resetCsrfCacheForTests();
    const assign = vi.fn();
    const orig = window.location;
    // @ts-expect-error override
    delete window.location;
    // @ts-expect-error stub
    window.location = { assign, origin: "https://app" };
    vi.stubGlobal("fetch", routeFetch({
      logout_url: "https://idp.example/logout?client_id=c&logout_uri=https%3A%2F%2Fapp%2F",
    }));
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: /log out/i }));
    await vi.waitFor(() => expect(assign).toHaveBeenCalledWith(
      "https://idp.example/logout?client_id=c&logout_uri=https%3A%2F%2Fapp%2F"));
    // @ts-expect-error restore
    window.location = orig;
  });

  it("logout falls back to / when no logout_url is returned", async () => {
    __resetCsrfCacheForTests();
    const assign = vi.fn();
    const orig = window.location;
    // @ts-expect-error override
    delete window.location;
    // @ts-expect-error stub
    window.location = { assign, origin: "https://app" };
    vi.stubGlobal("fetch", routeFetch({}));
    wrap(<SettingsDrawer open onOpenChange={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: /log out/i }));
    await vi.waitFor(() => expect(assign).toHaveBeenCalledWith("/"));
    // @ts-expect-error restore
    window.location = orig;
  });
});
