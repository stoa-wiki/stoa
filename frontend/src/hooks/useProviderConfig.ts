import { useQuery } from "@tanstack/react-query";
import { getSettings, type InstanceSettings } from "@/api/settings";

export type ProviderKey = "bedrock" | "openai" | "anthropic" | "google" | "ollama";

/** Is a given provider CONFIGURED (creds/URL present in the instance settings)? Mirrors
 *  ProvidersRegistry.isConfigured — "configured" means the operator set a key/region/URL, NOT that a
 *  live probe succeeded (that stronger "verified/earned" state is proven by ProvidersRegistry). This
 *  is the honest signal the onboarding auto-detect needs: "did the user already set up a real
 *  provider (in Settings, or via env before container start)?" The test stub is never counted. */
export function providerConfigured(p: ProviderKey, s: InstanceSettings): boolean {
  if (p === "bedrock") return !!s.aws_region || !!s.bedrock_api_key_set;
  if (p === "openai") return !!s.openai_api_key_set;
  if (p === "anthropic") return !!s.anthropic_api_key_set;
  if (p === "google") return !!s.google_api_key_set;
  return !!s.ollama_base_url; // ollama
}

const ALL: ProviderKey[] = ["anthropic", "bedrock", "google", "openai", "ollama"];

export interface ProviderConfigState {
  /** True once at least one REAL provider is configured (never the `fake` test stub). */
  anyConfigured: boolean;
  /** The configured providers, for showing which one is connected in the wizard. */
  configured: ProviderKey[];
  /** The instance's active llm_provider (may be `fake` in dev — treated as NOT configured). */
  llmProvider: string;
  isLoading: boolean;
  isError: boolean;
  settings: InstanceSettings | undefined;
}

/**
 * Reads the REAL provider-configuration signal from `GET /settings` (`*_api_key_set`, `aws_region`,
 * `ollama_base_url`, `llm_provider`) so the onboarding wizard can auto-detect whether a model is
 * already connected — whether set in Settings OR via env before the container started. The `fake`
 * dev/test provider is explicitly NOT counted as configured (hard rule: never guide a user toward
 * the test stub). Resilient: on a failed/blocked GET it reports `anyConfigured: false` (safe — the
 * wizard then invites a real setup rather than falsely claiming "connected").
 */
export function useProviderConfig(enabled = true): ProviderConfigState {
  const { data, isLoading, isError } = useQuery({
    queryKey: ["settings"],
    queryFn: getSettings,
    enabled,
    staleTime: 60 * 1000,
    retry: false,
  });

  const configured = data ? ALL.filter((p) => providerConfigured(p, data)) : [];
  // A configured provider only counts if the instance isn't sitting on the `fake` stub with nothing
  // real set up. If any real creds/URL/region exist, we honor them regardless of llm_provider.
  const anyConfigured = configured.length > 0;

  return {
    anyConfigured,
    configured,
    llmProvider: data?.llm_provider ?? "",
    isLoading,
    isError,
    settings: data,
  };
}
