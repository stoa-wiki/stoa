import { motion } from "motion/react";
import { FileText, MessageSquare, Mic, Quote, Sparkles } from "lucide-react";
import { Mark } from "@/components/patterns/Wordmark";
import { ClientLogo } from "./ClientLogos";

/**
 * The Connect hero visual. The
 * point to land is the two-way EXCHANGE over one MCP conduit: you send raw material (files, voice
 * notes, questions) IN; stoa sends grounded knowledge (cited answers, graph nodes) BACK. Two
 * clearly-directional lanes carry that traffic — terracotta (--primary) left→right "you send",
 * verdigris (--secondary-brand) right→left "stoa returns" — anchored to the client stack on the
 * left and the brain (the stoa mark) on the right so the arrows actually connect. Honors
 * reduced-motion via the global MotionConfig.
 */
const SEND_PACKETS = [
  { icon: FileText, label: "notes.pdf" },
  { icon: Mic, label: "voice memo" },
  { icon: MessageSquare, label: "“what’s blocking Q3?”" },
];
const RETURN_PACKETS = [
  { icon: Quote, label: "cited answer" },
  { icon: Sparkles, label: "graph nodes" },
];

/** A chip that travels along one lane, loops forever, staggered by `delay`. */
function Packet({ dir, tone, icon: Icon, label, delay, dur }: {
  dir: "in" | "out"; tone: string; icon: typeof FileText; label: string; delay: number; dur: number;
}) {
  const from = dir === "in" ? "2%" : "82%";
  const to = dir === "in" ? "82%" : "2%";
  return (
    <motion.div
      initial={{ left: from, opacity: 0 }}
      animate={{ left: [from, to], opacity: [0, 1, 1, 0] }}
      transition={{ duration: dur, delay, repeat: Infinity, repeatDelay: 0.6, ease: "easeInOut", times: [0, 0.12, 0.85, 1] }}
      style={{
        position: "absolute", top: "50%", translate: "0 -50%",
        display: "inline-flex", alignItems: "center", gap: 6, whiteSpace: "nowrap",
        background: "var(--card)", border: `1px solid color-mix(in oklab, ${tone} 42%, transparent)`,
        color: tone, borderRadius: 999, padding: "3px 9px 3px 7px", fontSize: 11, fontWeight: 600,
        boxShadow: "var(--shadow-sm)", pointerEvents: "none",
      }}
    >
      <Icon size={12} /> {label}
    </motion.div>
  );
}

const HERO_CLIENTS: { id: string; name: string }[] = [
  { id: "claude-ai", name: "Claude" },
  { id: "chatgpt", name: "ChatGPT" },
  { id: "claude-code", name: "Claude Code" },
];

export function ConnectHeroVisual() {
  return (
    <div
      className="mt-6 overflow-hidden rounded-[var(--radius)] border border-border bg-card p-[22px]"
      style={{ background: "radial-gradient(34rem 14rem at 50% 45%, var(--secondary-brand-soft), transparent 72%)" }}
    >
      <div className="flex items-center" style={{ gap: "clamp(10px, 3vw, 26px)" }}>
        {/* clients */}
        <div className="flex flex-none flex-col gap-2.5">
          {HERO_CLIENTS.map((c, i) => (
            <motion.div
              key={c.id}
              initial={{ opacity: 0, x: -12 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: i * 0.1 }}
              className="flex items-center gap-2.5 rounded-[10px] border border-border bg-card px-3 py-2 shadow-sm"
            >
              <ClientLogo id={c.id} size={18} />
              <span className="whitespace-nowrap text-[12.5px] font-medium">{c.name}</span>
            </motion.div>
          ))}
        </div>

        {/* the two-way conduit */}
        <div className="relative min-w-[120px] flex-1" style={{ height: 116 }}>
          <svg width="100%" height="116" viewBox="0 0 300 116" preserveAspectRatio="none" className="absolute inset-0">
            <defs>
              <marker id="ah-in" markerWidth="7" markerHeight="7" refX="5" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6 z" fill="var(--primary)" /></marker>
              <marker id="ah-out" markerWidth="7" markerHeight="7" refX="5" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6 z" fill="var(--secondary-brand)" /></marker>
            </defs>
            <line x1="4" y1="34" x2="292" y2="34" stroke="var(--primary)" strokeWidth="1.4" strokeDasharray="3 5" opacity="0.5" markerEnd="url(#ah-in)" />
            <line x1="296" y1="82" x2="8" y2="82" stroke="var(--secondary-brand)" strokeWidth="1.4" strokeDasharray="3 5" opacity="0.5" markerEnd="url(#ah-out)" />
          </svg>
          <span
            className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-border bg-background px-2 py-px font-mono text-[10px] font-bold tracking-[0.08em] text-muted-foreground"
          >
            MCP
          </span>
          <span className="key-label absolute left-1 -top-0.5 text-[9.5px] text-primary">you send →</span>
          <span className="key-label absolute right-1 -bottom-0.5 text-[9.5px] text-secondary-brand">← stoa returns</span>
          <div className="absolute inset-x-0" style={{ top: 34, height: 0 }}>
            {SEND_PACKETS.map((p, i) => (
              <Packet key={p.label} dir="in" tone="var(--primary)" icon={p.icon} label={p.label} delay={i * 1.5} dur={4.4} />
            ))}
          </div>
          <div className="absolute inset-x-0" style={{ top: 82, height: 0 }}>
            {RETURN_PACKETS.map((p, i) => (
              <Packet key={p.label} dir="out" tone="var(--secondary-brand)" icon={p.icon} label={p.label} delay={0.9 + i * 2.2} dur={4.4} />
            ))}
          </div>
        </div>

        {/* the brain */}
        <div className="relative flex-none" style={{ width: 96, height: 96, display: "grid", placeItems: "center" }}>
          <motion.div
            animate={{ scale: [1, 1.05, 1] }}
            transition={{ duration: 3, repeat: Infinity }}
            className="absolute inset-0 rounded-full border"
            style={{ background: "var(--primary-soft, color-mix(in oklab, var(--primary) 8%, transparent))", borderColor: "color-mix(in oklab, var(--primary) 30%, transparent)" }}
          />
          <Mark size={40} />
        </div>
      </div>
    </div>
  );
}
