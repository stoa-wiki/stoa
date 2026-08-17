import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Background, BackgroundVariant, Controls, Handle, Position, ReactFlow,
  ReactFlowProvider, useEdgesState, useNodesState, useReactFlow,
  type Edge, type Node, type NodeProps, type NodeTypes,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "@dagrejs/dagre";
import { typeColorVar, typeLabel } from "@/components/patterns/EntityType";
import type { GraphData, GraphNode } from "@/api/types";

/**
 * The signature knowledge-graph visual — "your documents become a mind." Rebuilt on React
 * Flow (@xyflow/react) + dagre to match the DESIGN'S INTERACTION BEHAVIOR (`KnowledgeGraph.tsx`),
 * not React Flow's library defaults.
 *
 * DRAG BUG FIX: an earlier build passed a `useMemo`-derived `nodes` array straight
 * into `<ReactFlow>` with NO `onNodesChange` handler. In React Flow's controlled mode the internal
 * drag deltas are only applied if you feed them back through `onNodesChange` — and worse, any
 * re-render (search typing, fitView) recomputed the memo and SNAPPED every node back to its dagre
 * position. So nodes never actually moved. The canonical fix (used here): drive node/edge state with
 * `useNodesState`/`useEdgesState`, wire `onNodesChange`/`onEdgesChange`, and RESEED that state from
 * the payload only when the data/layout actually changes (a ref-guarded effect) — so a drag sticks
 * and a data refresh still re-lays-out. Interaction is gated on `interactive` (explore mode, the
 * default) exactly like the design: `nodesDraggable`, `panOnDrag`, `zoomOnScroll`, `zoomOnPinch`,
 * `preventScrolling` all follow it. `zoomOnDoubleClick=false` so it never fights the drag/click.
 *
 * Click model (design): click the CENTER (focused) node → open its page; click a NEIGHBOR →
 * re-center on it (fetch its ego-subgraph). DATA-DRIVEN by the real `GET /brains/:id/graph` payload;
 * both themes read from tokens.
 *
 * MOBILE: on a touch device the graph is a deliberately SIMPLIFIED, view/pan/fit-view
 * experience — NOT full desktop parity. A full-bleed interactive canvas that captures every touch
 * would trap the user (they can't scroll the page past it), so on a coarse pointer we stop
 * `preventScrolling` (vertical page swipes pass through) and widen the zoom-out floor so `fitView`
 * can actually frame the wide LR dagre layout on a 360px screen. Pinch-zoom + drag still work; we
 * just don't make heavy graph editing first-class on a phone. On a fine pointer (desktop/trackpad)
 * every behavior is byte-identical to before — the mobile branch is gated on `(pointer: coarse)`.
 */
const NODE_W = 168;
const NODE_H = 52;

/** True on a touch-primary device (phone/tablet). Guarded for jsdom/SSR where matchMedia is absent
 *  (→ false, i.e. desktop behavior), matching the codebase's other matchMedia reads. A hook so the
 *  value is stable across renders and re-evaluated once on mount — the pointer kind doesn't change
 *  mid-session, so we don't subscribe to changes (keeps desktop render identical, no listener). */
function useCoarsePointer(): boolean {
  const [coarse] = useState(
    () =>
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(pointer: coarse)").matches,
  );
  return coarse;
}

/** The touch-vs-desktop React Flow tuning, extracted pure so the mobile contract is unit-testable
 *  without a live canvas (mirrors `graphClickAction`). On a FINE pointer every value equals the
 *  original desktop behavior, so desktop is byte-identical; the coarse branch is the mobile
 *  simplification (don't trap scroll, let fitView zoom out far enough, bigger tap targets). */
export function mobileGraphConfig(coarse: boolean): {
  preventScrolling: boolean;
  minZoom: number | undefined;
  fitPadding: number;
  enlargeControls: boolean;
} {
  return {
    // Desktop keeps `preventScrolling` (canvas owns the wheel). On touch we DON'T swallow scroll,
    // so a vertical page swipe passes through and the user is never trapped inside the canvas.
    preventScrolling: !coarse,
    // React Flow's default zoom floor is 0.5, too tight for the wide LR dagre layout on a 360px
    // phone → fitView would clip. Lower the floor on touch so fitView can frame the whole graph.
    minZoom: coarse ? 0.1 : undefined,
    // Trim fitView padding on a narrow touch screen so the wide layout frames as large as possible.
    fitPadding: coarse ? 0.08 : 0.18,
    // On touch, grow the zoom buttons to a ≥44px tap target (React Flow's default 26px is too small
    // for a finger). Rendered via a scoped <style> targeting React Flow's own class — a Tailwind
    // arbitrary variant can't express it (Tailwind reads `_` as a space, mangling the BEM `__`).
    enlargeControls: coarse,
  };
}

/** The ≥44px touch-target CSS for React Flow's zoom buttons, injected (scoped, only on touch) rather
 *  than set via Tailwind — the button class is a global BEM name React Flow owns, and Tailwind's
 *  arbitrary-variant syntax treats `_` as a space (so `[&_.react-flow__controls-button]` breaks). */
const COARSE_CONTROLS_CSS =
  ".react-flow__controls-button{width:44px;height:44px;max-width:44px;}";

/** Decide what a click does, mirroring the design: clicking the CURRENT center opens its page;
 *  clicking any NEIGHBOR re-centers on it. Before anything is focused, every click re-centers (so
 *  the first click expands the neighborhood; clicking the now-centered node opens it). Pure +
 *  exported so the interaction contract is unit-testable without a live React Flow canvas. */
export function graphClickAction(clickedId: string, focusId: string | null): "open" | "recenter" {
  return clickedId === focusId ? "open" : "recenter";
}

function layoutWithDagre(nodes: Node[], edges: Edge[]): Node[] {
  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({ rankdir: "LR", nodesep: 34, ranksep: 90, marginx: 24, marginy: 24 });
  nodes.forEach((n) => g.setNode(n.id, { width: NODE_W, height: NODE_H }));
  edges.forEach((e) => g.setEdge(e.source, e.target));
  dagre.layout(g);
  return nodes.map((n) => {
    const p = g.node(n.id);
    return { ...n, position: { x: p.x - NODE_W / 2, y: p.y - NODE_H / 2 } };
  });
}

interface ConceptNodeData extends Record<string, unknown> {
  node: GraphNode;
  focused: boolean;
  dimmed: boolean;
}

function ConceptCard({ data }: NodeProps) {
  const d = data as ConceptNodeData;
  const col = typeColorVar(d.node.type);
  return (
    <div
      title={d.node.label}
      style={{
        width: NODE_W, minHeight: NODE_H, boxSizing: "border-box", padding: "8px 12px",
        borderRadius: 12, border: `${d.focused ? 2 : 1.5}px solid ${col}`,
        background: `color-mix(in oklab, ${col} ${d.focused ? 20 : 13}%, var(--card))`,
        boxShadow: d.focused ? "var(--shadow-md)" : "var(--shadow-sm)",
        opacity: d.dimmed ? 0.34 : 1,
        cursor: "grab",
        transition: "opacity .25s, box-shadow .25s, border-color .25s",
      }}
    >
      <Handle type="target" position={Position.Left} style={{ opacity: 0, width: 1, height: 1 }} isConnectable={false} />
      <div style={{ display: "flex", alignItems: "center", gap: 7 }}>
        <span style={{ width: 8, height: 8, borderRadius: 999, background: col, flex: "none" }} />
        <span style={{ fontSize: 12.5, fontWeight: 650, color: "var(--foreground)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
          {d.node.label}
        </span>
      </div>
      <div style={{ fontSize: 9.5, fontWeight: 600, color: col, marginTop: 3, letterSpacing: "0.02em" }}>
        {typeLabel(d.node.type)}
      </div>
      <Handle type="source" position={Position.Right} style={{ opacity: 0, width: 1, height: 1 }} isConnectable={false} />
    </div>
  );
}

const nodeTypes: NodeTypes = { concept: ConceptCard };

// Build the laid-out node/edge arrays from the payload + current search query. Pure so the seed
// effect below can compare a stable signature and only reseed when the SHAPE actually changes.
function buildGraph(data: GraphData, q: string, interactive: boolean): { nodes: Node[]; edges: Edge[] } {
  const rawNodes: Node[] = data.nodes.map((n) => ({
    id: n.id,
    type: "concept",
    position: { x: 0, y: 0 },
    data: {
      node: n,
      focused: data.focus === n.id,
      // In-graph search dims the non-matches (never hides — keeps the shape legible).
      dimmed: q.length > 0 && !n.label.toLowerCase().includes(q),
    } as ConceptNodeData,
    // Per-node draggability follows explore mode (mirrors the design's `draggable: interactive`).
    draggable: interactive,
  }));
  const rawEdges: Edge[] = data.edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    label: e.relation || undefined,
    labelStyle: { fill: "var(--muted-foreground)", fontSize: 10 },
    labelBgStyle: { fill: "var(--card)", opacity: 0.85 },
    style: { stroke: "var(--line-strong)", strokeWidth: 1.4, opacity: 0.6 },
  }));
  return { nodes: layoutWithDagre(rawNodes, rawEdges), edges: rawEdges };
}

function GraphInner({
  data, query, interactive, onOpenNode, onExpandNode,
}: {
  data: GraphData;
  query: string;
  interactive: boolean;
  onOpenNode?: (id: string) => void;
  onExpandNode?: (id: string) => void;
}) {
  const { fitView } = useReactFlow();
  const q = query.trim().toLowerCase();
  // On a touch device the graph is view/pan/fit-view-simplified (see module docstring). Desktop
  // (fine pointer) → coarse is false → every prop below resolves to its original value, byte-identical.
  const coarse = useCoarsePointer();
  const mobile = mobileGraphConfig(coarse);

  // Controlled node/edge state (canonical React Flow pattern) — `onNodesChange` applies drag deltas
  // so a dragged node STAYS where the user drops it (the earlier bug: no handler → no persisted drag).
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

  // Reseed the graph ONLY when the payload/query shape changes (not on every drag-induced render).
  // We key off a cheap signature: the focus + the ordered node/edge ids + the query. A drag mutates
  // positions but not this signature, so it survives; a real data change reseeds + re-lays-out.
  const sig = useMemo(
    () => `${interactive ? "i" : "r"}|${data.focus ?? ""}|${q}|${data.nodes.map((n) => n.id).join(",")}|${data.edges.map((e) => e.id).join(",")}`,
    [data, q, interactive],
  );
  const seededSig = useMemo(() => ({ current: "" }), []); // stable ref across renders
  useEffect(() => {
    if (seededSig.current === sig) return;
    seededSig.current = sig;
    const built = buildGraph(data, q, interactive);
    setNodes(built.nodes);
    setEdges(built.edges);
  }, [sig, data, q, interactive, setNodes, setEdges, seededSig]);

  // Fit the view whenever we reseed (layout changed) — not on every drag. On a narrow touch screen
  // trim the padding so the wide LR layout frames as large as possible (paired with the lower
  // `minZoom` below, which lets fitView actually zoom out far enough to show it).
  useEffect(() => {
    const t = setTimeout(() => fitView({ padding: mobile.fitPadding, duration: 400 }), 60);
    return () => clearTimeout(t);
  }, [sig, fitView, mobile.fitPadding]);

  // The design's click model: click the CENTER (focused) node → open its page; click a NEIGHBOR
  // → re-center on it (fetch its ego-subgraph).
  const onNodeClick = useCallback(
    (_: unknown, node: Node) => {
      if (graphClickAction(node.id, data.focus ?? null) === "open") onOpenNode?.(node.id);
      else onExpandNode?.(node.id);
    },
    [data.focus, onOpenNode, onExpandNode],
  );

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      onNodesChange={onNodesChange}
      onEdgesChange={onEdgesChange}
      nodeTypes={nodeTypes}
      onNodeClick={onNodeClick}
      fitView
      nodesDraggable={interactive}
      nodesConnectable={false}
      elementsSelectable
      panOnDrag={interactive}
      zoomOnScroll={interactive}
      zoomOnPinch={interactive}
      preventScrolling={interactive && mobile.preventScrolling}
      minZoom={mobile.minZoom}
      zoomOnDoubleClick={false}
      proOptions={{ hideAttribution: true }}
      style={{ background: "transparent" }}
    >
      <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="var(--line-strong)" />
      {interactive && (
        <>
          {mobile.enlargeControls && <style>{COARSE_CONTROLS_CSS}</style>}
          <Controls position="bottom-right" showInteractive={false} />
        </>
      )}
    </ReactFlow>
  );
}

export function KnowledgeGraph({
  data, query = "", height = 520, interactive = true, onOpenNode, onExpandNode,
}: {
  data: GraphData;
  query?: string;
  /** A number (px) or any CSS length. GraphView passes "100%" so a RESPONSIVE wrapper owns the
   *  height (shorter on a phone, 520 on desktop — see GraphView); direct callers can pass px. */
  height?: number | string;
  /** Explore mode (the default): drag/pan/zoom are live. A future "mini" caller can pass false. */
  interactive?: boolean;
  onOpenNode?: (id: string) => void;
  onExpandNode?: (id: string) => void;
}) {
  return (
    <div style={{ width: "100%", height, position: "relative" }} data-testid="knowledge-graph">
      <ReactFlowProvider>
        <GraphInner
          data={data} query={query} interactive={interactive}
          onOpenNode={onOpenNode} onExpandNode={onExpandNode}
        />
      </ReactFlowProvider>
    </div>
  );
}
