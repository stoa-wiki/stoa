import { useState } from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { GuidedSetup } from "./GuidedSetup";
import { BrainProvider } from "@/state/BrainContext";
import * as client from "@/api/client";
import * as settingsApi from "@/api/settings";
import type { InstanceSettings } from "@/api/settings";

function baseSettings(over: Partial<InstanceSettings> = {}): InstanceSettings {
  return {
    llm_provider: "fake",
    ollama_base_url: "",
    aws_region: "",
    model_describe: "", model_extract: "", model_reconcile: "",
    model_chat: "", model_embed: "", model_reranker: "",
    openai_api_key_set: false,
    anthropic_api_key_set: false,
    google_api_key_set: false,
    bedrock_api_key_set: false,
    ...over,
  };
}

function renderGuide(props: Partial<React.ComponentProps<typeof GuidedSetup>> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BrainProvider>
        <MemoryRouter>
          <GuidedSetup open onClose={() => {}} onFinish={() => {}} {...props} />
        </MemoryRouter>
      </BrainProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(client, "listBrains").mockResolvedValue([] as never);
});

describe("GuidedSetup — onboarding wizard (surface 1)", () => {
  it("NEVER shows a user-facing 'fake' provider mention (hard rule)", async () => {
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings());
    renderGuide();
    await screen.findByRole("heading", { name: /connect a model/i });
    expect(document.body.textContent?.toLowerCase()).not.toContain("fake");
  });

  it("auto-detects a configured provider → the model step shows DONE", async () => {
    // A real Bedrock region is set (e.g. via env before container start) — step 0 is satisfied.
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2", llm_provider: "bedrock" }));
    renderGuide();
    // The model step reads as connected (the auto-detect confirmation card).
    expect(await screen.findByText(/you're connected/i)).toBeInTheDocument();
    // The left-rail model step carries a done affordance.
    await waitFor(() => {
      const step = screen.getByTestId("step-0");
      expect(step.getAttribute("data-done")).toBe("true");
    });
  });

  it("when NOT configured, offers REAL in-wizard provider setup (never guides to a test stub)", async () => {
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings());
    // Catalog probe for the registry's Verify — harmless empty.
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({} as never);
    renderGuide();
    await screen.findByRole("heading", { name: /connect a model/i });
    // The in-wizard provider setup surfaces real providers to configure ("Set one up now" section).
    expect(await screen.findByText(/set one up now/i)).toBeInTheDocument();
    // The model step is NOT done yet.
    await waitFor(() => expect(screen.getByTestId("step-0").getAttribute("data-done")).toBe("false"));
  });

  it("explains HOW stoa picks models (the auto-recommended framing)", async () => {
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2" }));
    renderGuide();
    // The connected confirmation renders alongside the how-stoa-picks explainer.
    await screen.findByText(/you're connected/i);
    // The "Auto (recommended)" framing + "you don't have to choose" appear (text split across nodes).
    expect(document.body.textContent).toContain("Auto (recommended)");
    expect(document.body.textContent).toContain("you don't have to choose");
  });

  it("'Create a brain' and 'Add a document' are TWO distinct steps", async () => {
    const user = userEvent.setup();
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2" }));
    renderGuide();
    await user.click(await screen.findByTestId("step-1"));
    expect(await screen.findByRole("heading", { name: /create a brain/i })).toBeInTheDocument();
    await user.click(screen.getByTestId("step-2"));
    expect(await screen.findByRole("heading", { name: /add a document/i })).toBeInTheDocument();
  });

  it("creating a brain in the brain step does NOT navigate away (stays in the wizard)", async () => {
    const user = userEvent.setup();
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2" }));
    const createSpy = vi.spyOn(client, "createBrain").mockResolvedValue({ id: "nb", name: "My Brain", description: "" } as never);
    renderGuide();
    // Go to the brain step.
    await user.click(await screen.findByTestId("step-1"));
    expect(await screen.findByRole("heading", { name: /create a brain/i })).toBeInTheDocument();
    // Create a brain inline.
    const nameField = await screen.findByLabelText(/brain name/i);
    await user.type(nameField, "My Brain");
    await user.click(screen.getByRole("button", { name: /^create$/i }));
    await waitFor(() => expect(createSpy).toHaveBeenCalledWith("My Brain", ""));
    // Still inside the wizard (the dialog + its heading are still mounted — no navigation closed it).
    expect(screen.getByRole("heading", { name: /create a brain/i })).toBeInTheDocument();
  });

  it("creating a brain AUTO-ADVANCES to the document step (no Continue click)", async () => {
    const user = userEvent.setup();
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2" }));
    vi.spyOn(client, "createBrain").mockResolvedValue({ id: "nb", name: "My Brain", description: "" } as never);
    renderGuide();
    await user.click(await screen.findByTestId("step-1"));
    await screen.findByRole("heading", { name: /create a brain/i });
    await user.type(await screen.findByLabelText(/brain name/i), "My Brain");
    await user.click(screen.getByRole("button", { name: /^create$/i }));
    // Auto-advanced to "Add a document" — WITHOUT the user clicking Continue.
    expect(await screen.findByRole("heading", { name: /add a document/i })).toBeInTheDocument();
    // …and the brain step is marked done.
    await waitFor(() => expect(screen.getByTestId("step-1").getAttribute("data-done")).toBe("true"));
  });

  it("an ALREADY-configured provider does NOT auto-skip the model step (no yank)", async () => {
    // modelReady is true from load → the step reads done, but the wizard must STAY on step 0 (the
    // auto-advance is edge-triggered on a genuine just-connected transition, not the baseline).
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2", llm_provider: "bedrock" }));
    renderGuide();
    // The model step shows connected + done…
    expect(await screen.findByText(/you're connected/i)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("step-0").getAttribute("data-done")).toBe("true"));
    // …but we're still ON step 0 (its heading is the active one), not yanked to "Create a brain".
    expect(screen.getByRole("heading", { name: /connect a model/i })).toBeInTheDocument();
  });

  it("the final step's button is a warm 'Enter your stoa', not 'Finish'", async () => {
    const user = userEvent.setup();
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2" }));
    renderGuide();
    // Jump to the last step (Ask a question).
    await user.click(await screen.findByTestId("step-4"));
    expect(await screen.findByRole("heading", { name: /ask a question/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /enter your stoa/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^finish$/i })).not.toBeInTheDocument();
  });

  it("skipping the brain step marks it CHECKED (visual pleasantness, not blocked)", async () => {
    const user = userEvent.setup();
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2" }));
    renderGuide();
    await user.click(await screen.findByTestId("step-1"));
    await screen.findByRole("heading", { name: /create a brain/i });
    // "Skip for now" advances AND marks the brain step done.
    await user.click(screen.getByRole("button", { name: /skip for now/i }));
    await waitFor(() => expect(screen.getByTestId("step-1").getAttribute("data-done")).toBe("true"));
    // And we've advanced to the document step.
    expect(await screen.findByRole("heading", { name: /add a document/i })).toBeInTheDocument();
  });

  it("the document step is a REAL in-place file picker (a real <input type=file>)", async () => {
    const user = userEvent.setup();
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2" }));
    renderGuide();
    await user.click(await screen.findByTestId("step-2"));
    const input = await screen.findByTestId("wizard-file-input") as HTMLInputElement;
    expect(input).toBeInstanceOf(HTMLInputElement);
    expect(input.type).toBe("file");
    // Picking a file shows it as ready + marks the step checked.
    const file = new File(["hello"], "notes.pdf", { type: "application/pdf" });
    await user.upload(input, file);
    expect(await screen.findByText("notes.pdf")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("step-2").getAttribute("data-done")).toBe("true"));
  });

  it("re-opening the wizard starts at STEP 1 (does not resume mid-way)", async () => {
    vi.spyOn(settingsApi, "getSettings").mockResolvedValue(baseSettings({ aws_region: "us-west-2" }));
    const user = userEvent.setup();
    // A controlled wrapper so the SAME GuidedSetup instance sees open toggle false→true (that's the
    // transition the reset hooks into — a remount would trivially start at 0 anyway).
    function Harness() {
      const [open, setOpen] = useState(true);
      return (
        <>
          {/* Only present while the modal is CLOSED (a modal dialog traps focus + aria-hides the
              rest of the page, so an always-mounted button would be unreachable). */}
          {!open && <button onClick={() => setOpen(true)}>reopen</button>}
          <GuidedSetup open={open} onClose={() => setOpen(false)} onFinish={() => {}} />
        </>
      );
    }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <BrainProvider>
          <MemoryRouter>
            <Harness />
          </MemoryRouter>
        </BrainProvider>
      </QueryClientProvider>,
    );
    // Jump to a later step.
    await user.click(await screen.findByTestId("step-3"));
    expect(await screen.findByRole("heading", { name: /review what stoa found/i })).toBeInTheDocument();
    // Close via the wizard's own Skip (fires onClose), then re-open — must land back on step 1.
    await user.click(screen.getByRole("button", { name: /^skip$/i }));
    await user.click(await screen.findByRole("button", { name: /^reopen$/i }));
    expect(await screen.findByRole("heading", { name: /connect a model/i })).toBeInTheDocument();
  });
});
