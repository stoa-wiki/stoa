import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { UsageMeter } from "./UsageMeter";

/**
 * The shared usage/cost meter — ONE presentational component authored in the OSS design layer and
 * imported inward by any consuming surface ("one meter, reused everywhere"). It renders human counts
 * (questions + documents this period) and a LABELED $ range ONLY when BOTH estimate ends are present
 * (the never-leak rule: a collaborator/never-leak view passes no $ props → no $ block). `hedged`
 * switches to the self-host "rough guess" framing (dashed border), else the "guiding estimate" framing.
 */
describe("UsageMeter", () => {
  it("renders the human counts + the period label", () => {
    render(<UsageMeter questions={12} documents={3} periodLabel="This month" />);
    expect(screen.getByTestId("usage-meter")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText(/this month/i)).toBeInTheDocument();
  });

  it("OMITS the $ block entirely when the estimate props are absent (never-leak)", () => {
    const { container } = render(
      <UsageMeter questions={5} documents={1} periodLabel="This month" />,
    );
    expect(screen.queryByTestId("usage-estimate")).toBeNull();
    // Not a single dollar sign renders anywhere when there's no estimate.
    expect(container.textContent).not.toContain("$");
  });

  it("shows a labeled $ range when BOTH ends are present", () => {
    render(
      <UsageMeter
        questions={10}
        documents={2}
        periodLabel="This month"
        estimateUsdLow={1.2}
        estimateUsdHigh={3.4}
        estimateLabel="Estimated cost — a guiding estimate, not a bill."
      />,
    );
    const est = screen.getByTestId("usage-estimate");
    expect(est).toBeInTheDocument();
    expect(est.textContent).toContain("$1.20");
    expect(est.textContent).toContain("$3.40");
    expect(screen.getByText(/not a bill/i)).toBeInTheDocument();
    // Non-hedged framing labels the range a "guiding estimate" (the parenthetical qualifier).
    expect(screen.getByText(/\(guiding estimate\)/i)).toBeInTheDocument();
    expect(screen.queryByText(/rough guess/i)).toBeNull();
  });

  it("hedged mode adds the 'rough guess' caveat + a dashed border", () => {
    render(
      <UsageMeter
        questions={10}
        documents={2}
        periodLabel="This month"
        estimateUsdLow={0.05}
        estimateUsdHigh={0.3}
        estimateLabel="Rough estimate — not a bill."
        hedged
      />,
    );
    expect(screen.getByTestId("usage-estimate")).toBeInTheDocument();
    expect(screen.getByText(/rough guess/i)).toBeInTheDocument();
    expect(screen.getByTestId("usage-meter").className).toContain("border-dashed");
  });

  it("treats a HALF range (only the low end) as absent — no $ block", () => {
    render(
      <UsageMeter
        questions={10}
        documents={2}
        periodLabel="This month"
        estimateUsdLow={1.2}
      />,
    );
    expect(screen.queryByTestId("usage-estimate")).toBeNull();
  });
});
