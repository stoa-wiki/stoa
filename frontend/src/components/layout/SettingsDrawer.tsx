import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, ShieldCheck, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { useMe } from "@/hooks/useMe";
import { useOnboardingControls } from "@/components/onboarding/OnboardingManager";
import { ProvidersRegistry } from "@/components/models/ProvidersRegistry";
import { ProviderModelPicker } from "@/components/models/ProviderModelPicker";
import { ConfirmModelChangeDialog, type ModelChange } from "@/components/models/ConfirmModelChangeDialog";
import { AuthGate } from "@/components/auth/AuthGate";
import { TokensPanel } from "@/components/auth/TokensPanel";
import { ConnectedAppsPanel } from "@/components/auth/ConnectedAppsPanel";
import { useHostingEdition } from "@/hooks/useHostingEdition";
import {
  getCatalog, getSettings, providerOf, putSettings, validateProvider, type SettingsUpdate,
} from "../../api/settings";
import { csrfHeaders } from "../../api/client";

// POST logout (revokes the session cookie), then navigate to the IdP logout URL the server returns
// so the IdP (Cognito) session ends too — else the IdP silently re-auths and the user is never
// actually logged out. Auth-gated, so this is only reachable where a session exists to end.
// /auth/logout is CSRF-protected, so we attach the X-CSRF-Token. Empty/absent logout_url (none-mode,
// no-metadata, non-oidc) → navigate to "/" exactly as before.
async function logout() {
  let url = "/";
  try {
    const res = await fetch("/api/auth/logout",
      { method: "POST", credentials: "include", headers: await csrfHeaders() });
    const data = await res.json().catch(() => ({}));
    if (data?.logout_url) url = data.logout_url;   // IdP logout ends the Cognito session too
  } finally {
    window.location.assign(url);
  }
}

const MODEL_FIELDS: { key: keyof SettingsUpdate; label: string }[] = [
  { key: "model_describe", label: "describe" },
  { key: "model_extract", label: "extract" },
  { key: "model_reconcile", label: "reconcile" },
  { key: "model_chat", label: "chat" },
  { key: "model_embed", label: "embed" },
  { key: "model_reranker", label: "reranker" },
];

export function SettingsDrawer({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const { openGuide } = useOnboardingControls();
  const me = useMe();
  // Whether to show the INSTANCE provider/model-defaults block. These are instance-owner-only writes
  // (PUT /api/settings). On a managed-hosted edition the signed-in user is not the instance owner, so the
  // Save would 403 and GET /settings shows the shared instance defaults rather than anything of theirs —
  // a broken + misleading surface. Hide it there; show it for every other edition → byte-identical for a
  // self-hoster (the gate is false).
  const showInstanceDefaults = useHostingEdition() !== "managed";
  const { data } = useQuery({ queryKey: ["settings"], queryFn: getSettings, enabled: open });
  const [draft, setDraft] = useState<SettingsUpdate>({});
  const [confirmOpen, setConfirmOpen] = useState(false);

  // Per-stage inference + embedder models, drafted over the loaded instance defaults. There's no
  // single "provider" anymore — each stage carries its own provider/model id (mix-and-match).
  const models: Record<string, string> = {
    describe: draft.model_describe ?? data?.model_describe ?? "",
    extract: draft.model_extract ?? data?.model_extract ?? "",
    reconcile: draft.model_reconcile ?? data?.model_reconcile ?? "",
    chat: draft.model_chat ?? data?.model_chat ?? "",
    embed: draft.model_embed ?? data?.model_embed ?? "",
    reranker: draft.model_reranker ?? data?.model_reranker ?? "",
  };
  const region = draft.aws_region ?? data?.aws_region ?? "";
  const baseUrl = draft.ollama_base_url ?? data?.ollama_base_url ?? "";

  const save = useMutation({
    mutationFn: () => putSettings(draft),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["settings"] });
      qc.invalidateQueries({ queryKey: ["catalog"] });
      setConfirmOpen(false);
      onOpenChange(false);
    },
  });

  // What the confirm dialog lists: each changed model field, computed from the draft against the
  // loaded settings. The embedder default only affects NEW brains; existing brains stay pinned — so
  // warn when the instance default embedder is being changed.
  const short = (v: string) => v.split("/").pop() || v;
  // The reranker can be cleared to off, so an empty value is meaningful — render it as
  // "None (off)" (not the generic "—") on both sides so the change reads honestly.
  const labelFor = (key: keyof SettingsUpdate, v: string) =>
    short(v) || (key === "model_reranker" ? "None (off)" : "—");
  const changes: ModelChange[] = MODEL_FIELDS.flatMap(({ key, label }) => {
    const to = draft[key] as string | undefined;
    const from = (data?.[key as keyof typeof data] as string | undefined) ?? "";
    return to !== undefined && to !== from
      ? [{ stage: label, from: labelFor(key, from), to: labelFor(key, to) }]
      : [];
  });
  const embedderWarning = !!draft.model_embed && draft.model_embed !== data?.model_embed;

  // Gate Apply on a real provider check: confirm the (effective) chat model is reachable with the
  // credentials in play. The chat model's id derives its provider, so we send a freshly-typed key
  // from the draft when present; otherwise rely on the key already stored server-side. Bedrock uses
  // the AWS chain + region.
  const validate = async () => {
    // Resolve the model to check: the drafted chat model, else the union catalog's chat default.
    let chatModel = models.chat;
    if (!chatModel) {
      const cat = await getCatalog();
      chatModel = cat.chat?.find((m) => m.is_default)?.id ?? cat.chat?.[0]?.id ?? "";
    }
    const provider = providerOf(chatModel);
    const creds: Record<string, string> = {};
    if (provider === "openai" && draft.openai_api_key) creds.openai_api_key = draft.openai_api_key;
    if (provider === "anthropic" && draft.anthropic_api_key) creds.anthropic_api_key = draft.anthropic_api_key;
    if (provider === "google" && draft.google_api_key) creds.google_api_key = draft.google_api_key;
    if (provider === "bedrock") {
      creds.aws_region = region || "us-west-2";
      if (draft.bedrock_api_key) creds.bedrock_api_key = draft.bedrock_api_key;
    }
    if (provider === "ollama") creds.ollama_base_url = baseUrl || "http://localhost:11434";
    return validateProvider({ provider, model: chatModel, mode: "chat", ...creds });
  };

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent>
        <SheetHeader><SheetTitle>Models &amp; providers</SheetTitle></SheetHeader>
        <div className="mt-4 space-y-4 overflow-y-auto">
          {showInstanceDefaults && (
            <p className="text-xs text-muted-foreground">
              These are the instance defaults — new brains inherit them. Per-brain overrides live in each brain’s ⚙ Models tab.
            </p>
          )}

          {/* Re-open the guided setup walkthrough (re-openable from Settings, not only
              ⌘K/Home — the user created a brain and couldn't get back to the wizard). */}
          <button
            type="button"
            onClick={() => { onOpenChange(false); openGuide(); }}
            className="flex w-full items-center gap-2.5 rounded-[var(--radius)] border border-border bg-card px-3.5 py-2.5 text-left transition-colors hover:border-primary/40"
          >
            <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-primary-soft text-primary">
              <Sparkles className="size-4" aria-hidden />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[13px] font-medium">Setup walkthrough</span>
              <span className="block text-[11.5px] text-muted-foreground">Re-open the guided first-run steps anytime</span>
            </span>
          </button>
          {/* The INSTANCE provider/model-defaults block — hidden under the managed edition (see
              showInstanceDefaults above). Byte-identical for every other edition: the gate is true, so
              this renders exactly as before. */}
          {showInstanceDefaults && (
            <>
              {/* OWNER-ONLY, READ-ONLY: the approved inference boundary (egress-lock). Rendered only once
                  we positively know the caller is the instance owner AND settings have loaded — an
                  everyday / non-owner user sees nothing new. The boundary is env-only (set via redeploy),
                  so this is purely informational — there is no control to change it here. */}
              {data && me.isOwner && <ModelBoundaryNotice prefixes={data.model_allowed_prefixes ?? []} />}
              {data && (
                <ProvidersRegistry
                  settings={data}
                  region={region}
                  baseUrl={baseUrl}
                  onCredsChange={(patch) => setDraft((d) => ({ ...d, ...patch }))}
                />
              )}
              <ProviderModelPicker
                scope="instance"
                models={models}
                onChange={(patch) => setDraft((d) => ({
                  ...d,
                  model_describe: patch.models.describe, model_extract: patch.models.extract,
                  model_reconcile: patch.models.reconcile, model_chat: patch.models.chat,
                  model_embed: patch.models.embed, model_reranker: patch.models.reranker,
                }))}
              />
              <div className="flex justify-end">
                <Button disabled={save.isPending} onClick={() => setConfirmOpen(true)}>
                  {save.isPending && <Loader2 className="size-4 animate-spin" aria-hidden />} Save
                </Button>
              </div>
              {save.isError && <p className="text-xs text-destructive">Couldn’t save settings. Try again.</p>}
              <ConfirmModelChangeDialog
                open={confirmOpen}
                changes={changes}
                embedderWarning={embedderWarning}
                validate={validate}
                onOpenChange={setConfirmOpen}
                onConfirm={() => save.mutate()}
              />
            </>
          )}
          <AuthGate>
            <div className="space-y-6 border-t pt-4">
              <TokensPanel />
              <ConnectedAppsPanel />
              <button className="text-sm underline" onClick={logout}>Log out</button>
            </div>
          </AuthGate>
        </div>
      </SheetContent>
    </Sheet>
  );
}

/**
 * OWNER-ONLY, READ-ONLY notice of the approved inference boundary (the egress-lock allowlist). Mirrors
 * the read-only hosting-badge card pattern in views/brain/SettingsTab.tsx (a calm bordered card + an
 * icon + explanatory prose) — there is no control here because the boundary is env-only, changeable
 * only via redeploy. When set, it names the exact litellm provider prefixes this deployment may reach;
 * when unset (empty list), it says so plainly so the absence reads as intentional, not broken.
 */
function ModelBoundaryNotice({ prefixes }: { prefixes: string[] }) {
  return (
    <div className="flex items-start gap-3 rounded-[var(--radius)] border border-border bg-card p-3.5">
      <ShieldCheck className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
      <div className="min-w-0 flex-1 text-[12.5px] leading-relaxed text-ink-soft">
        {prefixes.length > 0 ? (
          <>
            This instance only sends AI to{" "}
            {prefixes.map((p, i) => (
              <span key={p}>
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-[11.5px]">{p}</code>
                {i < prefixes.length - 1 ? ", " : ""}
              </span>
            ))}{" "}
            — set by your administrator (change via redeploy).
          </>
        ) : (
          "No model boundary set — all configured providers are allowed."
        )}
      </div>
    </div>
  );
}
