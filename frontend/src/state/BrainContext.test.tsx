import { describe, it, expect } from "vitest";
import { render, screen, act } from "@testing-library/react";
import { BrainProvider, useBrainState } from "./BrainContext";

function Probe() {
  const s = useBrainState();
  return (
    <div>
      <span data-testid="active">{s.activeBrainId ?? "none"}</span>
      <span data-testid="model">{s.model}</span>
      <span data-testid="combined">{s.combinedBrainIds.join(",")}</span>
      <button onClick={() => s.setActiveBrainId("b1")}>set</button>
      <button onClick={() => s.toggleCombined("b2")}>combine</button>
      <button onClick={() => s.setModel("other")}>model</button>
    </div>
  );
}

describe("BrainContext", () => {
  it("defaults: no active brain, no per-request model override, empty combined", () => {
    render(<BrainProvider><Probe /></BrainProvider>);
    expect(screen.getByTestId("active").textContent).toBe("none");
    // model defaults to "" — no per-request override, so /ask uses the brain's configured chat model
    expect(screen.getByTestId("model").textContent).toBe("");
    expect(screen.getByTestId("combined").textContent).toBe("");
  });

  it("updates active brain, model, and combined set", () => {
    render(<BrainProvider><Probe /></BrainProvider>);
    act(() => { screen.getByText("set").click(); });
    expect(screen.getByTestId("active").textContent).toBe("b1");
    act(() => { screen.getByText("combine").click(); });
    expect(screen.getByTestId("combined").textContent).toBe("b2");
    act(() => { screen.getByText("model").click(); });
    expect(screen.getByTestId("model").textContent).toBe("other");
  });

  it("stages composer-picked files and drains them exactly once (surface 3 hand-off)", () => {
    let consumed: File[] = [];
    function FilesProbe() {
      const s = useBrainState();
      return (
        <div>
          <span data-testid="pending">{s.pendingIngestFiles.map((f) => f.name).join(",")}</span>
          <button onClick={() => s.stagePendingFiles([new File(["x"], "a.pdf"), new File(["y"], "b.txt")])}>stage</button>
          <button onClick={() => { consumed = s.consumePendingFiles(); }}>consume</button>
        </div>
      );
    }
    render(<BrainProvider><FilesProbe /></BrainProvider>);
    act(() => { screen.getByText("stage").click(); });
    expect(screen.getByTestId("pending").textContent).toBe("a.pdf,b.txt");
    act(() => { screen.getByText("consume").click(); });
    expect(consumed.map((f) => f.name)).toEqual(["a.pdf", "b.txt"]);
    expect(screen.getByTestId("pending").textContent).toBe(""); // drained
    // A second drain yields nothing (never re-queues stale files).
    act(() => { screen.getByText("consume").click(); });
    expect(consumed).toEqual([]);
  });

  it("prunes a brain from the combined set when it becomes active", () => {
    function PruneProbe() {
      const s = useBrainState();
      return (
        <div>
          <span data-testid="active">{s.activeBrainId ?? "none"}</span>
          <span data-testid="combined">{s.combinedBrainIds.join(",")}</span>
          <button onClick={() => s.toggleCombined("b2")}>combine</button>
          <button onClick={() => s.setActiveBrainId("b2")}>activate-b2</button>
        </div>
      );
    }
    render(<BrainProvider><PruneProbe /></BrainProvider>);
    act(() => { screen.getByText("combine").click(); });
    expect(screen.getByTestId("combined").textContent).toBe("b2");
    // making b2 active must remove it from combined (no double-send)
    act(() => { screen.getByText("activate-b2").click(); });
    expect(screen.getByTestId("active").textContent).toBe("b2");
    expect(screen.getByTestId("combined").textContent).toBe("");
  });
});
