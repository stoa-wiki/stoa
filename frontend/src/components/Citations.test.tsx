import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { Citations } from "./Citations";
import type { Citation } from "../api/types";

describe("Citations", () => {
  it("shows the brain name when citations span >= 2 distinct brain_id", () => {
    const cites: Citation[] = [
      { n: 1, source_title: "a.txt", ref: "chunk:1", brain_id: "b1", brain_name: "Work" },
      { n: 2, source_title: "b.txt", ref: "chunk:2", brain_id: "b2", brain_name: "Personal" },
    ];
    render(<Citations citations={cites} />);
    expect(screen.getByText(/Work/)).toBeInTheDocument();
    expect(screen.getByText(/Personal/)).toBeInTheDocument();
  });

  it("does NOT show a brain name for a single brain", () => {
    const cites: Citation[] = [
      { n: 1, source_title: "a.txt", ref: "chunk:1", brain_id: "b1", brain_name: "Work" },
      { n: 2, source_title: "b.txt", ref: "chunk:2", brain_id: "b1", brain_name: "Work" },
    ];
    render(<Citations citations={cites} />);
    expect(screen.queryByText(/Work/)).not.toBeInTheDocument();
    expect(screen.getByText(/a\.txt/)).toBeInTheDocument();
  });

  it("does NOT crash or show a label when brain_id is absent (legacy payload)", () => {
    const cites: Citation[] = [
      { n: 1, source_title: "a.txt", ref: "chunk:1" },
      { n: 2, source_title: "b.txt", ref: "chunk:2" },
    ];
    render(<Citations citations={cites} />);
    expect(screen.getByText(/a\.txt/)).toBeInTheDocument();
  });
});
