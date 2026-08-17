import { describe, it, expect, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { KnowledgeGraph } from "./KnowledgeGraph";
import type { GraphData } from "@/api/types";

// React Flow measures the DOM; jsdom returns 0×0, so we stub ResizeObserver + a nonzero
// getBoundingClientRect so nodes mount + can be measured. This is enough to assert the DRAGGABLE
// wiring (the class React Flow applies when nodesDraggable + per-node draggable are on) — the actual
// pointer-drag is exercised live via Playwright (jsdom has no layout/pointer engine).
beforeEach(() => {
  global.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
  Element.prototype.getBoundingClientRect = function () {
    return { width: 800, height: 520, top: 0, left: 0, right: 800, bottom: 520, x: 0, y: 0, toJSON: () => {} } as DOMRect;
  };
});

const data: GraphData = {
  nodes: [
    { id: "n1", label: "Q3 Launch", type: "project" },
    { id: "n2", label: "Marcus Feld", type: "person" },
  ],
  edges: [{ id: "e1", source: "n1", target: "n2", relation: "owns" }],
  focus: null,
  truncated: false,
  total_nodes: 2,
} as unknown as GraphData;

describe("KnowledgeGraph — draggable nodes", () => {
  it("renders nodes with React Flow's draggable wiring in interactive (explore) mode", async () => {
    render(<KnowledgeGraph data={data} interactive height={520} />);
    // The node cards render (by label).
    expect(await screen.findByText("Q3 Launch")).toBeInTheDocument();
    // React Flow marks draggable nodes with the `draggable` class once nodesDraggable is on and the
    // per-node `draggable` flag is set — this is the wiring that was missing in an earlier build.
    await waitFor(() => {
      const nodes = document.querySelectorAll(".react-flow__node");
      expect(nodes.length).toBe(2);
      expect([...nodes].every((n) => n.classList.contains("draggable"))).toBe(true);
    });
  });

  it("does NOT mark nodes draggable when interactive is false (a future mini/read-only view)", async () => {
    render(<KnowledgeGraph data={data} interactive={false} height={320} />);
    expect(await screen.findByText("Q3 Launch")).toBeInTheDocument();
    await waitFor(() => {
      const nodes = document.querySelectorAll(".react-flow__node");
      expect(nodes.length).toBe(2);
      expect([...nodes].some((n) => n.classList.contains("draggable"))).toBe(false);
    });
  });
});
