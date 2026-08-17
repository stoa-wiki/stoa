import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { AnimatePresence, motion } from "motion/react";
import { ArrowLeft, Globe, KeyRound, LayoutGrid, Wand2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ViewSwitcher } from "@/components/patterns/ViewSwitcher";
import { CLIENTS } from "./registry";
import { ConnectDialog } from "./ConnectDialog";
import { ConnectWizard, OtherClientCard } from "./ConnectWizard";
import { SkillCallout } from "./SkillCallout";
import { ConnectHeroVisual } from "./ConnectHeroVisual";
import { ClientLogo, FALLBACK_LOGO_IDS } from "./ClientLogos";
import { isPrivateOrigin } from "./InstallRenderer";
import { useAuthEnabled } from "./useAuthEnabled";
import type { ClientEntry } from "./types";

// The /connect page. Two modes via a
// segmented switcher (Guided vs. All clients):
//   • "Guided" (default) — the product-first wizard: click Connect → ≤3 dead-simple questions → ONE
//     correct copy-and-go result, never a dead path (ConnectWizard). Functionality unchanged.
//   • "All clients" — the card grid + ConnectDialog, now with real client logos, for browsing.
// Additions: a warm hero + the animated two-way MCP conduit visual, a Back button,
// real client logos, and our agentskills.io skill callout is KEPT.

const GROUPS: { title: string; category: ClientEntry["category"] }[] = [
  { title: "Chat clients", category: "chat-client" },
  { title: "Editors", category: "editor" },
  { title: "Agents", category: "agent" },
  { title: "Command line", category: "cli" },
];

// The classic card grid — the "All clients" tab body, now with real brand logos.
function ClientGrid({ origin, authEnabled }: { origin: string; authEnabled: boolean }) {
  const [selected, setSelected] = useState<ClientEntry | null>(null);
  return (
    <div className="space-y-8">
      {GROUPS.map((g) => {
        const items = CLIENTS.filter((c) => c.category === g.category);
        if (!items.length) return null;
        return (
          <section key={g.category} className="space-y-3">
            <h2 className="key-label">{g.title}</h2>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {items.map((c) => (
                <motion.div key={c.id} whileHover={{ y: -3 }}>
                  <Card
                    onClick={() => setSelected(c)}
                    className="edge-highlight h-full cursor-pointer flex-row items-center gap-3 p-4 shadow-sm transition-colors hover:border-primary/30 hover:bg-surface-hover"
                  >
                    <span className="grid size-10 shrink-0 place-items-center rounded-[11px] border border-border bg-secondary">
                      <ClientLogo id={c.id} size={22} />
                    </span>
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium">{c.name}</div>
                      <div className="flex items-center gap-1 truncate text-[11px] text-muted-foreground">
                        {c.authMethods[0] === "oauth"
                          ? <><Globe className="size-3" aria-hidden /> Browser sign-in</>
                          : <><KeyRound className="size-3" aria-hidden /> Token / one-click</>}
                      </div>
                    </div>
                  </Card>
                </motion.div>
              ))}
            </div>
          </section>
        );
      })}
      {/* The "Other" fallback — the same generic-MCP card as the guided wizard, so an unlisted client
          is never a dead end in either tab. */}
      <OtherClientCard origin={origin} />
      {selected && (
        <ConnectDialog client={selected} origin={origin} open onOpenChange={(o) => !o && setSelected(null)}
          authEnabled={authEnabled} />
      )}
    </div>
  );
}

// Dev-only note (localhost origins only): in split-dev the gallery injects window.location.origin as
// the connect URL — on :5173 that's http://localhost:5173/mcp, which now transparently forwards to the
// backend via the Vite dev proxy (see vite.config.ts). This one line sets that expectation so a user
// eyeballing the suggested URL isn't surprised it points at the frontend port. Gated on
// isPrivateOrigin so it NEVER shows on a public/deployed origin (production single-origin needs no note).
export function DevLocalNote({ origin }: { origin: string }) {
  if (!isPrivateOrigin(origin)) return null;
  return (
    <p className="rounded-md border border-dashed px-3 py-2 text-[11px] text-muted-foreground">
      <span aria-hidden>🛠</span> Running locally? The connect URL below (
      <code className="rounded bg-muted px-1 py-0.5">{origin}/mcp</code>) forwards to your stoa backend
      automatically in dev.
    </p>
  );
}

type Mode = "guided" | "all";

export function ConnectGallery() {
  const navigate = useNavigate();
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  // Fetch auth config once at the connect UI's mount. Defaults to true (auth ON is the safe
  // assumption) while loading / on error — the token-mint UI only hides once we CONFIRM auth is off.
  const authEnabled = useAuthEnabled();
  const [mode, setMode] = useState<Mode>("guided");

  return (
    <div className="mx-auto max-w-[1000px] px-6 pb-20 pt-8">
      {/* A Back button so Connect is never a dead end. */}
      <Button variant="ghost" size="sm" className="mb-4" onClick={() => navigate(-1)}>
        <ArrowLeft className="size-4" aria-hidden /> Back
      </Button>

      {/* Hero — warmer, less jargon. */}
      <div className="text-center">
        <span className="key-label text-secondary-brand">Use stoa from anywhere</span>
        <h1 className="mt-3 font-display text-[clamp(28px,4vw,40px)] tracking-[-0.03em]">
          Connect stoa to your tools
        </h1>
        <p className="mx-auto mt-2.5 max-w-[540px] text-[15.5px] leading-relaxed text-ink-soft">
          stoa plugs into the AI tools you already use — Claude, ChatGPT, your editor, the terminal —
          so you can ask your brain and cite it right where you work. Pick an app and we'll show you
          the one thing to paste.
        </p>
      </div>

      {/* The animated two-way MCP conduit. */}
      <ConnectHeroVisual />

      {/* Dev-only expectation-setter for the split-dev :5173/mcp URL (localhost origins only). */}
      <div className="mt-4">
        <DevLocalNote origin={origin} />
      </div>

      {/* Guided vs. All clients — the segmented switcher. */}
      <div className="mt-6 flex justify-center">
        <ViewSwitcher<Mode>
          value={mode}
          onChange={setMode}
          layoutId="connect-mode"
          options={[
            { value: "guided", label: <><Wand2 className="size-3.5" aria-hidden /> Guided</> },
            { value: "all", label: <><LayoutGrid className="size-3.5" aria-hidden /> All clients</> },
          ]}
        />
      </div>

      <div className="mt-6">
        <AnimatePresence mode="wait">
          {mode === "guided" ? (
            <motion.div key="guided" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.18 }}>
              <ConnectWizard origin={origin} authEnabled={authEnabled} />
            </motion.div>
          ) : (
            <motion.div key="all" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.18 }}>
              <ClientGrid origin={origin} authEnabled={authEnabled} />
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      {/* KEEP our agentskills.io skill callout (a nice touch that's ours). A quiet,
          persistent note under both views. */}
      <div className="mt-8">
        <SkillCallout variant="banner" />
      </div>

      {/* Honesty note: two client marks are styled fallbacks pending an official asset. */}
      <p className="mt-5 text-center text-[11px] text-muted-foreground/80">
        Client logos use each product's official brand mark. {" "}
        <span className="italic">
          {FALLBACK_LOGO_IDS.join(" & ")} use a styled placeholder until an official mark is available.
        </span>
      </p>
    </div>
  );
}
