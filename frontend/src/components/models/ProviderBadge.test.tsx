import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { ProviderBadge } from "./ProviderBadge";

describe("ProviderBadge", () => {
  it("renders a monogram with the provider name as a tooltip", () => {
    render(<ProviderBadge provider="openai" />);
    const el = screen.getByTitle("OpenAI");
    expect(el).toBeInTheDocument();
    expect(el.textContent).toBe("AI"); // monogram
  });

  it("renders the Google monogram with its name as a tooltip", () => {
    render(<ProviderBadge provider="google" />);
    const el = screen.getByTitle("Google");
    expect(el).toBeInTheDocument();
    expect(el.textContent).toBe("GO"); // monogram
  });

  it("renders the logo image when logoUrl is given", () => {
    render(<ProviderBadge provider="bedrock" logoUrl="/logos/bedrock.svg" />);
    const img = screen.getByRole("img", { name: /bedrock/i });
    expect(img).toHaveAttribute("src", "/logos/bedrock.svg");
  });

  it("falls back gracefully for an unknown provider", () => {
    render(<ProviderBadge provider="weird" />);
    expect(screen.getByTitle("weird")).toBeInTheDocument();
  });
});
