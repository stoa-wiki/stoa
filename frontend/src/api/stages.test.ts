import { describe, it, expect } from "vitest";
import { ANALYZE_STAGES, modelFromDetail, stagesFor } from "./stages";

describe("modelFromDetail", () => {
  it("extracts the model id after 'via'", () => {
    expect(modelFromDetail("via us.anthropic.claude-opus-4-8"))
      .toBe("us.anthropic.claude-opus-4-8");
    expect(modelFromDetail("embedding chunks 4/12 · via amazon.titan-embed-text-v2:0"))
      .toBe("amazon.titan-embed-text-v2:0");
  });

  it("returns empty string for non-model details", () => {
    expect(modelFromDetail("MarkItDown")).toBe("");
    expect(modelFromDetail("")).toBe("");
  });
});

describe("stagesFor", () => {
  it("analyze auto ends in embed, review ends in staging", () => {
    expect(stagesFor("analyze", false).at(-1)).toBe("embed");
    expect(stagesFor("analyze", true).at(-1)).toBe("staging");
  });
  it("commit and reanalyze have their own sequences", () => {
    expect(stagesFor("commit", true)).toEqual(["load_staged", "embed"]);
    expect(stagesFor("reanalyze", true)).toEqual(["extract", "reconcile", "render_pages", "staging"]);
  });
  it("describe runs after convert, before denoise", () => {
    expect(ANALYZE_STAGES.indexOf("describe")).toBe(ANALYZE_STAGES.indexOf("convert") + 1);
    expect(ANALYZE_STAGES.indexOf("describe")).toBeLessThan(ANALYZE_STAGES.indexOf("denoise"));
  });
});
