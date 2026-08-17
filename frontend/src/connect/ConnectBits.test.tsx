import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { StepRail, ToolSurface, WriteSafetyNote } from "./ConnectBits";
import { MCP_TOOL_SURFACE } from "./generated/tool-surface";

// The Connect page's ported prototype presentational bits. Faithful ports of the
// prototype's StepRail (a 3-beat progress rail), ToolSurface (the 5-tool "what X can do" table,
// DERIVED from the live manifest), and the "Read-only by default" write-safety promise.

describe("StepRail (prototype 3-beat progress rail)", () => {
  it("renders all three beats when a transport step is needed", () => {
    render(<StepRail step={1} needsTransport />);
    expect(screen.getByText(/choose app/i)).toBeInTheDocument();
    expect(screen.getByText(/how it connects/i)).toBeInTheDocument();
    expect(screen.getByText(/copy & connect/i)).toBeInTheDocument();
  });

  it("drops the middle transport beat when it's not needed (public-only / single-path client)", () => {
    render(<StepRail step={2} needsTransport={false} />);
    expect(screen.getByText(/choose app/i)).toBeInTheDocument();
    expect(screen.queryByText(/how it connects/i)).not.toBeInTheDocument();
    expect(screen.getByText(/copy & connect/i)).toBeInTheDocument();
  });

  it("marks the current beat active and past beats done (a check, not the number)", () => {
    render(<StepRail step={3} needsTransport />);
    // The final beat is active; the earlier beats are marked complete with a check icon (aria-hidden),
    // so there are two 'done' checks (beats 1 and 2) present in the rail.
    const rail = screen.getByTestId("connect-step-rail");
    expect(within(rail).getAllByTestId("beat-done").length).toBe(2);
  });
});

describe("ToolSurface (the 5-tool MCP surface, derived from the manifest)", () => {
  it("lists every tool from the live manifest with its summary", () => {
    render(<ToolSurface />);
    for (const t of MCP_TOOL_SURFACE) {
      expect(screen.getByText(t.name)).toBeInTheDocument();
      expect(screen.getByText(t.summary)).toBeInTheDocument();
    }
    // The write tool is flagged so a user sees which one can change their brain.
    expect(screen.getAllByText(/write/i).length).toBeGreaterThan(0);
  });
});

describe("WriteSafetyNote (the read-only-by-default promise)", () => {
  it("states read-only by default and that writing is opt-in per brain", () => {
    render(<WriteSafetyNote clientName="Cursor" />);
    expect(screen.getByText(/read-only by default/i)).toBeInTheDocument();
    expect(screen.getByText(/per brain/i)).toBeInTheDocument();
  });
});
