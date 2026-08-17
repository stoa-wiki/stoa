import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { OnboardingManager, useOnboardingControls } from "./OnboardingManager";
import { BrainProvider } from "@/state/BrainContext";
import * as client from "@/api/client";
import * as settingsApi from "@/api/settings";

function renderManager() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  function ReopenButton() {
    const { openGuide } = useOnboardingControls();
    return <button onClick={openGuide}>reopen-guide</button>;
  }
  return render(
    <QueryClientProvider client={qc}>
      <BrainProvider>
        <MemoryRouter>
          <OnboardingManager>
            <ReopenButton />
          </OnboardingManager>
        </MemoryRouter>
      </BrainProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  try { localStorage.clear(); } catch { /* ignore */ }
  vi.spyOn(client, "listBrains").mockResolvedValue([]);
  vi.spyOn(client, "setOnboarding").mockResolvedValue({ completed: true });
  // GuidedSetup's model step auto-detects providers via GET /settings — a bare (unconfigured) stub.
  vi.spyOn(settingsApi, "getSettings").mockResolvedValue({
    llm_provider: "fake", ollama_base_url: "", aws_region: "",
    model_describe: "", model_extract: "", model_reconcile: "",
    model_chat: "", model_embed: "", model_reranker: "",
    openai_api_key_set: false, anthropic_api_key_set: false, google_api_key_set: false, bedrock_api_key_set: false,
  } as never);
  vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({} as never);
});

describe("OnboardingManager — first-run", () => {
  it("auto-shows the welcome tour for a NEW user (not completed + no brains)", async () => {
    vi.spyOn(client, "getOnboarding").mockResolvedValue({ completed: false });
    renderManager();
    // The welcome tour appears with its first "what is stoa" slide.
    expect(await screen.findByText(/drop in anything you read/i)).toBeInTheDocument();
  });

  it("does NOT show the tour when the SERVER flag says completed (survives a localStorage clear)", async () => {
    // localStorage was just cleared (beforeEach) — the ONLY signal is the server flag. This is the
    // exact UX bug the server-side flag fixes: a cache clear must not re-onboard a done user.
    vi.spyOn(client, "getOnboarding").mockResolvedValue({ completed: true });
    renderManager();
    await waitFor(() => expect(client.getOnboarding).toHaveBeenCalled());
    // Give the effect a tick; the tour must never appear.
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/drop in anything you read/i)).not.toBeInTheDocument();
  });

  it("does NOT auto-show for a returning user who already has brains", async () => {
    vi.spyOn(client, "getOnboarding").mockResolvedValue({ completed: false });
    vi.spyOn(client, "listBrains").mockResolvedValue([
      { id: "b1", name: "Research", description: "" },
    ]);
    renderManager();
    await waitFor(() => expect(client.getOnboarding).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/drop in anything you read/i)).not.toBeInTheDocument();
  });

  it("hands off Welcome → Guided setup, and finishing records completion SERVER-SIDE", async () => {
    vi.spyOn(client, "getOnboarding").mockResolvedValue({ completed: false });
    const setSpy = vi.spyOn(client, "setOnboarding").mockResolvedValue({ completed: true });
    renderManager();

    await screen.findByText(/drop in anything you read/i);
    // Click through to the last slide → "Set me up".
    const next = screen.getByRole("button", { name: /next/i });
    await userEvent.click(next);
    await userEvent.click(screen.getByRole("button", { name: /next/i }));
    await userEvent.click(screen.getByRole("button", { name: /next/i }));
    await userEvent.click(await screen.findByRole("button", { name: /set me up/i }));

    // The guided setup opens on its first step.
    expect(await screen.findByRole("heading", { name: /connect a model/i })).toBeInTheDocument();

    // Skipping the guide records completion server-side (never re-annoy).
    await userEvent.click(screen.getByRole("button", { name: /skip/i }));
    await waitFor(() => expect(setSpy).toHaveBeenCalledWith(true));
  });

  it("can be re-opened on demand (⌘K / Home 'Quick setup')", async () => {
    vi.spyOn(client, "getOnboarding").mockResolvedValue({ completed: true });
    renderManager();
    await waitFor(() => expect(client.getOnboarding).toHaveBeenCalled());
    // Not auto-shown (completed), but the control re-opens the guide.
    await userEvent.click(screen.getByText("reopen-guide"));
    expect(await screen.findByRole("heading", { name: /connect a model/i })).toBeInTheDocument();
  });
});
