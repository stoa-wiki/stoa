import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Loader2, XCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ProviderBadge } from "./ProviderBadge";
import { getCatalog, validateProvider, type InstanceSettings } from "../../api/settings";

const PROVIDERS = ["bedrock", "openai", "anthropic", "google", "ollama"] as const;
type Provider = (typeof PROVIDERS)[number];

const NAME: Record<Provider, string> = {
  bedrock: "Bedrock", openai: "OpenAI", anthropic: "Anthropic", google: "Google", ollama: "Ollama",
};

function isConfigured(p: Provider, s: InstanceSettings): boolean {
  if (p === "bedrock") return !!s.aws_region || !!s.bedrock_api_key_set;
  if (p === "openai") return !!s.openai_api_key_set;
  if (p === "anthropic") return !!s.anthropic_api_key_set;
  if (p === "google") return !!s.google_api_key_set;
  return !!s.ollama_base_url; // ollama
}

// Honest, earned status: green is proven by a live probe, never asserted from presence.
type ProbeState = { ok: boolean; text: string; models?: string[] } | "loading" | undefined;
type Status = "unconfigured" | "not_tested" | "connected" | "unreachable";

function statusOf(configured: boolean, probe: ProbeState, touched: boolean): Status {
  if (!configured) return "unconfigured";
  if (probe && probe !== "loading" && !touched) return probe.ok ? "connected" : "unreachable";
  return "not_tested";
}

const STATUS_LABEL: Record<Status, string> = {
  unconfigured: "not configured",
  not_tested: "not tested",
  connected: "connected",
  unreachable: "can’t connect",
};

export function ProvidersRegistry({ settings, region, baseUrl, onCredsChange }: {
  settings: InstanceSettings;
  region?: string;
  baseUrl?: string;
  onCredsChange: (patch: Record<string, string>) => void;
}) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [keyInput, setKeyInput] = useState<Record<string, string>>({});
  const [verify, setVerify] = useState<Record<string, ProbeState>>({});
  // A field edited since the last probe drops a prior green/red back to amber ("not tested").
  const [touched, setTouched] = useState<Record<string, boolean>>({});

  async function onVerify(p: Provider) {
    setTouched((t) => ({ ...t, [p]: false }));
    setVerify((v) => ({ ...v, [p]: "loading" }));
    try {
      const creds: Record<string, string> = {};
      if (p === "openai" && keyInput.openai) creds.openai_api_key = keyInput.openai;
      if (p === "anthropic" && keyInput.anthropic) creds.anthropic_api_key = keyInput.anthropic;
      if (p === "google" && keyInput.google) creds.google_api_key = keyInput.google;
      if (p === "ollama") creds.ollama_base_url = baseUrl || settings.ollama_base_url || "http://localhost:11434";
      if (p === "bedrock") creds.aws_region = region || settings.aws_region || "us-west-2";
      // Probe the provider's catalog default chat model rather than a hardcoded id, so Verify
      // never drifts from the backend DEFAULTS (single-provider catalog mode exists for this).
      const cat = await getCatalog(p);
      const model = cat.chat?.find((m) => m.is_default)?.id || cat.chat?.[0]?.id || "";
      const r = await validateProvider({ provider: p, model, mode: "chat", ...creds });
      setVerify((v) => ({ ...v, [p]: { ok: r.ok, text: r.message, models: r.models } }));
    } catch {
      setVerify((v) => ({ ...v, [p]: { ok: false, text: "Couldn’t verify — check the settings and try again." } }));
    }
  }

  // Ollama's probe is cheap, local, and free (a GET /api/tags) — so auto-run it once for a
  // CONFIGURED Ollama to make the honest status appear without a click. Paid providers stay
  // manual (Verify costs a token round-trip); an unconfigured Ollama is never probed.
  const didAutoProbe = useRef(false);
  useEffect(() => {
    if (didAutoProbe.current) return;
    if (isConfigured("ollama", settings)) { didAutoProbe.current = true; void onVerify("ollama"); }
  }, [settings]);  // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="space-y-2">
      <div className="text-[10px] uppercase tracking-wide text-muted-foreground">Configured providers</div>
      {PROVIDERS.map((p) => {
        const configured = isConfigured(p, settings);
        const expanded = open[p];
        const v = verify[p];
        return (
          <div key={p} className="rounded-lg border border-border/60 p-3">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-2 font-medium"><ProviderBadge provider={p} /> {NAME[p]}</span>
              {(() => {
                const st = statusOf(configured, v, !!touched[p]);
                const color = st === "connected" ? "text-emerald-600"
                  : st === "not_tested" ? "text-amber-600"
                  : st === "unreachable" ? "text-destructive" : "text-muted-foreground";
                return (
                  <span data-testid={`provider-status-${p}`} className={`text-xs ${color}`}>
                    {st === "unconfigured"
                      ? <button data-testid={`add-${p}`} onClick={() => setOpen((o) => ({ ...o, [p]: !o[p] }))}
                                className="underline underline-offset-2">not configured — add</button>
                      : <>● {STATUS_LABEL[st]}</>}
                  </span>
                );
              })()}
            </div>

            {(configured || expanded) && (
              <div className="mt-2 space-y-2">
                {p === "openai" && (
                  <div className="space-y-1">
                    <Label htmlFor="reg-openai-key">OpenAI API key</Label>
                    <Input id="reg-openai-key" type="password"
                           placeholder={settings.openai_api_key_set ? "•••••••• (set — leave blank to keep)" : "sk-…"}
                           value={keyInput.openai ?? ""}
                           onChange={(e) => { setKeyInput((k) => ({ ...k, openai: e.target.value })); setTouched((t) => ({ ...t, openai: true })); onCredsChange({ openai_api_key: e.target.value }); }} />
                  </div>
                )}
                {p === "anthropic" && (
                  <div className="space-y-1">
                    <Label htmlFor="reg-anthropic-key">Anthropic API key</Label>
                    <Input id="reg-anthropic-key" type="password"
                           placeholder={settings.anthropic_api_key_set ? "•••••••• (set — leave blank to keep)" : "sk-ant-…"}
                           value={keyInput.anthropic ?? ""}
                           onChange={(e) => { setKeyInput((k) => ({ ...k, anthropic: e.target.value })); setTouched((t) => ({ ...t, anthropic: true })); onCredsChange({ anthropic_api_key: e.target.value }); }} />
                    <p className="text-[11px] text-muted-foreground">Anthropic has no embedding model — pick a separate embedder below.</p>
                  </div>
                )}
                {p === "google" && (
                  <div className="space-y-1">
                    <Label htmlFor="reg-google-key">Google API key</Label>
                    <Input id="reg-google-key" type="password"
                           placeholder={settings.google_api_key_set ? "•••••••• (set — leave blank to keep)" : "AIza…"}
                           value={keyInput.google ?? ""}
                           onChange={(e) => { setKeyInput((k) => ({ ...k, google: e.target.value })); setTouched((t) => ({ ...t, google: true })); onCredsChange({ google_api_key: e.target.value }); }} />
                  </div>
                )}
                {p === "ollama" && (
                  <div className="space-y-1">
                    <Label htmlFor="reg-ollama-url">Ollama server URL</Label>
                    <Input id="reg-ollama-url" placeholder="http://localhost:11434"
                           value={baseUrl ?? settings.ollama_base_url}
                           onChange={(e) => { setTouched((t) => ({ ...t, ollama: true })); onCredsChange({ ollama_base_url: e.target.value }); }} />
                  </div>
                )}
                {p === "bedrock" && (
                  <div className="space-y-1">
                    <p className="text-xs">✓ Uses the AWS credentials stoa runs with — nothing to paste.</p>
                    <Label htmlFor="reg-bedrock-region">Region</Label>
                    <Input id="reg-bedrock-region" value={region ?? settings.aws_region}
                           onChange={(e) => { setTouched((t) => ({ ...t, bedrock: true })); onCredsChange({ aws_region: e.target.value }); }} />
                  </div>
                )}
                <div className="flex items-center gap-2">
                  <Button type="button" variant="secondary" size="sm" data-testid={`verify-${p}`}
                          disabled={v === "loading"} onClick={() => onVerify(p)}>
                    {v === "loading" && <Loader2 className="size-4 animate-spin" aria-hidden />} Verify
                  </Button>
                  {v && v !== "loading" && (
                    <span className={`flex items-center gap-1 text-xs ${v.ok ? "text-emerald-600" : "text-destructive"}`}>
                      {v.ok ? <CheckCircle2 className="size-3.5" aria-hidden /> : <XCircle className="size-3.5" aria-hidden />}
                      {v.text}
                    </span>
                  )}
                </div>
                {v && v !== "loading" && v.ok && v.models && v.models.length > 0 && (
                  <p className="text-[11px] text-muted-foreground">{v.models.join(", ")} · {v.models.length} models available</p>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
