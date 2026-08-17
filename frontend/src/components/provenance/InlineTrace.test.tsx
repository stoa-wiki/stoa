import { describe, it, expect } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { InlineTrace } from "./InlineTrace";
import type { RetrievalTrace } from "@/api/types";

// A rich trace: per-passage scores, per-stage funnel counts, real detail lines, and a models map.
const RICH: RetrievalTrace = {
  stages: [
    { name: "vector", ran: true, detail: "", selected: 40 },
    { name: "lexical", ran: true, detail: "", selected: 12 },
    { name: "fuse", ran: true, detail: "", candidates: 52, selected: 45 },
    { name: "gate", ran: true, detail: "high confidence (cross-arm agreement 2)" },
    { name: "rerank", ran: true, detail: "local", candidates: 45, selected: 8 },
    { name: "graph_walk", ran: true, detail: "ppr (full-map, 20 nodes)" },
    { name: "assemble", ran: true, detail: "" },
  ],
  seed_source_ids: ["s1"],
  context_source_ids: ["s1", "s2"],
  graph_depth: 1,
  chunks: [
    { source_title: "q3.md", text: "Revenue grew 40 percent in Q3.", score: 0.87 },
    { source_title: "q4.md", text: "Guidance raised for Q4.", score: 0.42 },
  ],
  concepts: [{ name: "Revenue", type: "metric" }],
  models: { embed: "bedrock/titan-embed", rerank: "local/ms-marco", chat: "bedrock/claude" },
};

function open(trace: RetrievalTrace | null) {
  render(<InlineTrace trace={trace} sources={[]} />);
  fireEvent.click(screen.getByTestId("inline-trace-toggle"));
}

describe("InlineTrace — richer provenance (scores, funnel, models, promoted detail)", () => {
  it("renders a per-passage relevance score on each chunk", () => {
    open(RICH);
    const scores = screen.getAllByTestId("trace-chunk-score").map((el) => el.textContent);
    expect(scores).toContain("0.87");
    expect(scores).toContain("0.42");
  });

  it("renders a candidate → kept funnel on the stages that narrow", () => {
    open(RICH);
    expect(screen.getByTestId("trace-funnel-fuse").textContent).toBe("52 → 45");
    expect(screen.getByTestId("trace-funnel-rerank").textContent).toBe("45 → 8");
  });

  it("renders a 'Models used' line naming the embed / rerank / chat models", () => {
    open(RICH);
    const models = screen.getByTestId("trace-models");
    expect(within(models).getByText("bedrock/titan-embed")).toBeInTheDocument();
    expect(within(models).getByText("local/ms-marco")).toBeInTheDocument();
    expect(within(models).getByText("bedrock/claude")).toBeInTheDocument();
  });

  it("promotes the backend's per-stage detail into a legible line (gate reason, PPR nodes)", () => {
    open(RICH);
    expect(screen.getByTestId("trace-detail-gate").textContent).toContain(
      "cross-arm agreement 2",
    );
    expect(screen.getByTestId("trace-detail-graph_walk").textContent).toContain("20 nodes");
  });

  it("degrades gracefully when the new fields are absent (older backend / minimal trace)", () => {
    const minimal: RetrievalTrace = {
      stages: [
        { name: "vector", ran: true },
        { name: "rerank", ran: false, detail: "off" },
      ],
      seed_source_ids: [],
      context_source_ids: ["s1"],
      graph_depth: 0,
      chunks: [{ source_title: "notes.md", text: "some text" }],
      concepts: [],
      // no models, no scores, no funnel counts
    };
    open(minimal);
    // the body still renders, no crash, and no fabricated affordances.
    expect(screen.getByTestId("inline-trace-body")).toBeInTheDocument();
    expect(screen.queryByTestId("trace-models")).not.toBeInTheDocument();
    expect(screen.queryByTestId("trace-chunk-score")).not.toBeInTheDocument();
    expect(screen.queryByTestId("trace-funnel-vector")).not.toBeInTheDocument();
    // the 'off' detail is still promoted to a line.
    expect(screen.getByTestId("trace-detail-rerank").textContent).toBe("off");
  });
});
