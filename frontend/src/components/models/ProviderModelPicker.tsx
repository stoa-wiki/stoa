import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { getCatalog, providerOf, type ModelOption } from "../../api/settings";
import { ProviderBadge } from "./ProviderBadge";

const INFERENCE_STAGES = ["describe", "extract", "reconcile", "chat"] as const;

export interface PickerProps {
  scope: "instance" | "brain";
  models: Record<string, string>;
  onChange: (patch: { models: Record<string, string> }) => void;
}

/** Group an option list by provider, preserving first-seen provider order. */
function byProvider(opts: ModelOption[]): [string, ModelOption[]][] {
  const groups = new Map<string, ModelOption[]>();
  for (const o of opts) {
    const p = o.provider ?? "";
    (groups.get(p) ?? groups.set(p, []).get(p)!).push(o);
  }
  return [...groups.entries()];
}

function shortName(id: string): string {
  return id.split("/").pop() || id;
}

/** Custom model-id field. Keeps a local draft seeded from `value` so each keystroke accumulates
 *  locally (and emits the full id) even before the parent round-trips the new `models` back; an
 *  external `value` change (e.g. picking from the dropdown) still syncs in. */
function CustomIdInput({ value, onCommit }: { value: string; onCommit: (id: string) => void }) {
  const [draft, setDraft] = useState(value);
  useEffect(() => { setDraft(value); }, [value]);
  return (
    <Input value={draft} className="h-8 font-mono text-xs"
           placeholder="provider/model — e.g. ollama_chat/llama4"
           onChange={(e) => { setDraft(e.target.value); onCommit(e.target.value); }} />
  );
}

export function ProviderModelPicker({ scope, models, onChange }: PickerProps) {
  // Union catalog across all configured providers (no provider arg).
  const { data: catalog } = useQuery({ queryKey: ["catalog", "union"], queryFn: () => getCatalog() });
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  function setStage(stage: string, id: string) {
    onChange({ models: { ...models, [stage]: id } });
  }

  return (
    <div className="space-y-2">
      {INFERENCE_STAGES.map((stage) => {
        const opts = catalog?.[stage] ?? [];
        const value = models[stage] || opts.find((o) => o.is_default)?.id || "";
        const provider = providerOf(value);
        const meta = opts.find((o) => o.id === value);
        const open = !!expanded[stage];
        return (
          <div key={stage} className="rounded-md border border-border/60">
            <div className="grid grid-cols-[24px_84px_1fr] items-center gap-2 p-1.5">
              <button type="button" aria-label={`expand ${stage}`} data-testid={`expand-${stage}`}
                      onClick={() => setExpanded((e) => ({ ...e, [stage]: !e[stage] }))}
                      className="flex size-6 items-center justify-center text-muted-foreground">
                <ChevronRight className={`size-4 transition-transform ${open ? "rotate-90" : ""}`} aria-hidden />
              </button>
              <Label className="text-xs capitalize text-muted-foreground">{stage}</Label>
              <div className="flex items-center gap-2">
                {provider && <ProviderBadge provider={provider} />}
                <Select value={value} onValueChange={(v) => setStage(stage, v)}>
                  <SelectTrigger className="h-8 text-xs" data-testid={`stage-${stage}`}><SelectValue placeholder="default" /></SelectTrigger>
                  <SelectContent>
                    {byProvider(opts).map(([prov, list]) => (
                      <SelectGroup key={prov}>
                        <SelectLabel className="text-[10px] uppercase tracking-wide">{prov}</SelectLabel>
                        {list.map((o) => (
                          <SelectItem key={o.id} value={o.id} className="text-xs">
                            {o.label}{o.supports_tools === false ? " · no tools" : ""}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
            {open && (
              <div className="space-y-2 border-t border-border/60 bg-muted/30 p-2">
                <div className="flex flex-wrap gap-3 text-[11px] text-muted-foreground">
                  {meta?.context_window ? <span>ctx {Math.round(meta.context_window / 1000)}k</span> : null}
                  {meta?.supports_tools === false ? <span className="text-amber-600">no tool-calling</span> : null}
                  {provider ? <span>provider {provider}</span> : null}
                </div>
                <div className="space-y-1">
                  <Label className="text-[10px] uppercase tracking-wide text-muted-foreground">Custom model id</Label>
                  <CustomIdInput value={value} onCommit={(id) => setStage(stage, id)} />
                  <p className="text-[10px] text-muted-foreground">
                    Not in the list? Enter any provider/model id. Validated on Save.
                  </p>
                </div>
              </div>
            )}
          </div>
        );
      })}

      {/* Embedder — set apart; pinned per brain (re-embed), selectable at instance scope. */}
      {(() => {
        const embedOpts = catalog?.embed ?? [];
        const embedDefault = embedOpts.find((o) => o.is_default)?.id || "";
        const effectiveEmbed = models.embed || embedDefault;
        const localOpt = embedOpts.find((o) => o.id.startsWith("local/"));
        // No usable embedder resolvable (empty selection AND no catalog default — the
        // Anthropic case, since Anthropic ships no embeddings API). Prompt with the two choices
        // instead of a silent blank dropdown: enable the free local embedder in one click, or add a
        // secondary embed-provider key above.
        const needsEmbedder = scope === "instance" && !effectiveEmbed;
        return (
          <div className="rounded-md border border-amber-500/40 bg-amber-500/5">
            {needsEmbedder && (
              <div data-testid="embed-needed-prompt"
                   className="border-b border-amber-500/40 p-2 text-[11px] text-foreground">
                <p className="font-medium">Pick an embedder to finish setup.</p>
                <p className="mt-0.5 text-muted-foreground">
                  Your chat provider has no embeddings API. Choose one of two ways to embed:
                </p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4 text-muted-foreground">
                  <li>
                    Run the free, on-device embedder — no extra key, stays on your machine.
                    {localOpt ? (
                      <button type="button" data-testid="use-local-embedder"
                              onClick={() => setStage("embed", localOpt.id)}
                              className="ml-1 font-medium text-primary underline underline-offset-2">
                        Use the local embedder
                      </button>
                    ) : (
                      <span className="ml-1 font-mono text-[10px]">
                        install <code>stoa[embedder-local]</code> to enable
                      </span>
                    )}
                  </li>
                  <li>Or add an OpenAI or Voyage key above, then pick it below.</li>
                </ul>
              </div>
            )}
            <div className="grid grid-cols-[24px_84px_1fr] items-center gap-2 p-1.5">
              <span className="flex size-6 items-center justify-center text-amber-600" aria-hidden>⬡</span>
              <Label className="text-xs capitalize text-muted-foreground">embedder</Label>
              {scope === "brain" ? (
                <div className="flex items-center gap-2 text-xs">
                  {models.embed ? <ProviderBadge provider={providerOf(models.embed)} /> : null}
                  <span>{shortName(models.embed || embedDefault || "—")}</span>
                  <span className="text-muted-foreground">change via Re-embed →</span>
                </div>
              ) : (
                <Select value={effectiveEmbed}
                        onValueChange={(v) => setStage("embed", v)}>
                  <SelectTrigger className="h-8 text-xs" data-testid="stage-embed"><SelectValue placeholder="default" /></SelectTrigger>
                  <SelectContent>
                    {byProvider(embedOpts).map(([prov, list]) => (
                      <SelectGroup key={prov}>
                        <SelectLabel className="text-[10px] uppercase tracking-wide">{prov}</SelectLabel>
                        {list.map((o) => (
                          <SelectItem key={o.id} value={o.id} className="text-xs">
                            {o.label}{o.dim ? ` · ${o.dim}d` : ""}{o.provider === "local" ? " · free, on-device" : ""}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </div>
            {/* Pinned-per-brain caveat: changing the embedder re-indexes (re-embeds) the whole brain. */}
            <p className="px-2 pb-1.5 text-[10px] text-muted-foreground">
              The embedder is pinned per brain — changing it re-indexes that brain.
            </p>
          </div>
        );
      })()}

      {/* Reranker — optional cross-encoder rescoring. Editable at BOTH scopes, with a None (off)
          option. The off sentinel is "" on the wire (what the backend expects), but Radix forbids
          an empty SelectItem value, so the None item uses "__none__" and is mapped back to "". */}
      <div className="grid grid-cols-[24px_84px_1fr] items-center gap-2 rounded-md border border-border/60 p-1.5">
        <span className="flex size-6 items-center justify-center text-muted-foreground" aria-hidden>⇅</span>
        <Label className="text-xs capitalize text-muted-foreground">reranker</Label>
        <div className="flex items-center gap-2">
          {models.reranker ? <ProviderBadge provider={providerOf(models.reranker)} /> : null}
          <Select value={models.reranker ? models.reranker : "__none__"}
                  onValueChange={(v) => setStage("reranker", v === "__none__" ? "" : v)}>
            <SelectTrigger className="h-8 text-xs" data-testid="stage-reranker"><SelectValue placeholder="None (off)" /></SelectTrigger>
            <SelectContent>
              {byProvider(catalog?.reranker ?? []).map(([prov, list]) => (
                <SelectGroup key={prov || "__none__"}>
                  {prov ? (
                    <SelectLabel className="text-[10px] uppercase tracking-wide">{prov}</SelectLabel>
                  ) : null}
                  {list.map((o) => (
                    <SelectItem key={o.id || "__none__"} value={o.id || "__none__"} className="text-xs">
                      {o.label}
                    </SelectItem>
                  ))}
                </SelectGroup>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
    </div>
  );
}
