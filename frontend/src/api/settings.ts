import { request } from "./client";

export interface InstanceSettings {
  llm_provider: string;
  ollama_base_url: string;
  aws_region: string;
  model_describe: string; model_extract: string; model_reconcile: string;
  model_chat: string; model_embed: string; model_reranker: string;
  openai_api_key_set: boolean;
  anthropic_api_key_set: boolean;
  google_api_key_set: boolean;
  bedrock_api_key_set: boolean;
  // OWNER-ONLY, READ-ONLY: the approved inference boundary (the egress-lock allowlist of litellm
  // provider prefixes, from STOA_MODEL_ALLOWED_PREFIXES). The backend populates this ONLY for the
  // instance owner — absent (undefined) for a non-owner. `[]` = no boundary set (feature off). It is
  // env-only and never writable in-app (deliberately not on SettingsUpdate).
  model_allowed_prefixes?: string[];
}

export interface SettingsUpdate {
  llm_provider?: string;
  openai_api_key?: string; anthropic_api_key?: string; google_api_key?: string; bedrock_api_key?: string;
  ollama_base_url?: string; aws_region?: string;
  model_describe?: string; model_extract?: string; model_reconcile?: string;
  model_chat?: string; model_embed?: string; model_reranker?: string;
}

export interface ModelOption {
  id: string; label: string; is_default: boolean; provider?: string;
  context_window?: number; input_cost_per_token?: number; supports_tools?: boolean; dim?: number;
}
export type ProviderCatalog = Record<string, ModelOption[]>;

/** Derive the provider key from a litellm model id by its prefix — the frontend mirror of the
 *  backend's `provider_of` (and `LiteLLMProvider._params_for`): `ollama_chat/`→`ollama`, a bare id
 *  is `openai` (litellm's default), empty→empty. Single source of this derivation on the client. */
export function providerOf(modelId: string): string {
  if (!modelId) return "";
  const prefix = modelId.includes("/") ? modelId.split("/", 1)[0] : "openai";
  return prefix === "ollama_chat" ? "ollama" : prefix;
}

export interface ValidateRequest {
  provider: string; model: string; mode: "chat" | "embedding";
  openai_api_key?: string; anthropic_api_key?: string; google_api_key?: string; bedrock_api_key?: string;
  ollama_base_url?: string; aws_region?: string;
}
export interface ValidateResult { ok: boolean; message: string; models?: string[]; }

export interface BrainModels {
  stages: Record<string, { model: string; provider: string }>;
  embedder: { model: string; provider: string; dim: number | null };
  reranker: { model: string; provider: string };
}

export function getSettings(): Promise<InstanceSettings> {
  return request<InstanceSettings>("/settings", { method: "GET" });
}
export function putSettings(body: SettingsUpdate): Promise<InstanceSettings> {
  return request<InstanceSettings>("/settings", {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
}
export function getCatalog(provider?: string): Promise<ProviderCatalog> {
  const q = provider ? `?provider=${encodeURIComponent(provider)}` : "";
  return request<ProviderCatalog>(`/models/catalog${q}`, { method: "GET" });
}
export function validateProvider(body: ValidateRequest): Promise<ValidateResult> {
  return request<ValidateResult>("/settings/validate-provider", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
}
export function getBrainModels(brainId: string): Promise<BrainModels> {
  return request<BrainModels>(`/brains/${brainId}/models`, { method: "GET" });
}
export function putBrainModels(brainId: string, overrides: Record<string, string>): Promise<unknown> {
  return request(`/brains/${brainId}/models`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ overrides }),
  });
}
