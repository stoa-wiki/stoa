import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useLocation } from "react-router-dom";
import { BrainProvider } from "../../state/BrainContext";
import { TooltipProvider } from "../../components/ui/tooltip";
import { SettingsTab } from "./SettingsTab";
import type { Brain } from "../../api/types";
import * as client from "../../api/client";
import * as settingsApi from "../../api/settings";
import * as authApi from "../../api/auth";
import * as instanceApi from "../../api/instance";
import * as download from "@/lib/download";
import { __getToasts, __resetToasts } from "@/components/ui/toast";

const BRAIN: Brain = { id: "b1", name: "Research", description: "papers" };

function wrap(brain: Brain = BRAIN) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <BrainProvider>
          <MemoryRouter>
            <SettingsTab brain={brain} />
          </MemoryRouter>
        </BrainProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

const UNION = {
  chat: [
    { id: "bedrock/us.anthropic.claude-opus-4-8", label: "claude-opus-4-8", is_default: true, provider: "bedrock" },
    { id: "openai/gpt-5.5", label: "gpt-5.5", is_default: false, provider: "openai" },
  ],
  reranker: [
    { id: "", label: "None (off)", is_default: true, provider: "" },
    { id: "bedrock/cohere.rerank-v3-5:0", label: "cohere.rerank-v3-5:0", is_default: false, provider: "bedrock" },
  ],
};

beforeEach(() => {
  vi.restoreAllMocks();
  __resetToasts();
  // Auth OFF by default (single-operator) → the who-can-access + connected-apps sections show the
  // fallback copy, not the sharing UI.
  vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: false, mode: "none", group_sharing: false } as never);
  vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" } as never);
  vi.spyOn(settingsApi, "getBrainModels").mockResolvedValue({
    stages: {
      describe: { model: "ollama_chat/qwen3:8b", provider: "ollama" },
      extract: { model: "openai/gpt-5.5", provider: "openai" },
      reconcile: { model: "openai/gpt-5.5", provider: "openai" },
      chat: { model: "bedrock/us.anthropic.claude-opus-4-8", provider: "bedrock" },
    },
    embedder: { model: "bedrock/amazon.titan-embed-text-v2:0", provider: "bedrock", dim: 1024 },
    reranker: { model: "", provider: "" },
  } as never);
  vi.spyOn(settingsApi, "getCatalog").mockResolvedValue(UNION as never);
  vi.spyOn(settingsApi, "validateProvider").mockResolvedValue({ ok: true, message: "Connected." } as never);
});

describe("SettingsTab", () => {
  it("shows the hosting badge (read-only) reflecting the instance edition, never auto-detected", async () => {
    wrap();
    expect(await screen.findByText(/where it lives/i)).toBeInTheDocument();
    // The edition comes ONLY from the instance flag (mocked self-hosted) — the badge reads it.
    expect(screen.getAllByText(/self-hosted/i).length).toBeGreaterThan(0);
  });

  it("reflects a managed edition when the instance flag says so (still never auto-detected)", async () => {
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "managed" } as never);
    wrap();
    expect(await screen.findAllByText(/managed/i)).toBeTruthy();
    await waitFor(() => expect(screen.getAllByText(/managed/i).length).toBeGreaterThan(0));
  });

  it("the saved models summary shows a per-stage provider badge for the mix", async () => {
    wrap();
    await waitFor(() => expect(screen.getByTestId("models-saved-summary")).toBeInTheDocument());
    const summary = screen.getByTestId("models-saved-summary");
    const { getAllByTitle } = within(summary);
    expect(getAllByTitle("OpenAI").length).toBeGreaterThan(0);
    expect(getAllByTitle("Ollama").length).toBeGreaterThan(0);
    expect(getAllByTitle("Bedrock").length).toBeGreaterThan(0);
  });

  it("shows all SIX stages in the which-model-does-what summary (describe/extract/reconcile/chat/embedder/reranker)", async () => {
    wrap();
    const summary = await screen.findByTestId("models-saved-summary");
    for (const stage of ["describe", "extract", "reconcile", "chat", "embedder", "reranker"]) {
      expect(within(summary).getByText(stage)).toBeInTheDocument();
    }
    // Collapsed default explains the Auto-recommended framing.
    expect(within(summary).getByText(/Auto \(recommended\)/i)).toBeInTheDocument();
  });

  it("editing a stage + Save → confirm → putBrainModels with the override", async () => {
    const put = vi.spyOn(settingsApi, "putBrainModels").mockResolvedValue({} as never);
    wrap();
    // The per-stage picker lives behind the Customize toggle (design framing).
    await userEvent.click(await screen.findByRole("button", { name: /customize/i }));
    await waitFor(() => expect(screen.getByTestId("stage-chat")).toBeInTheDocument());

    await userEvent.click(screen.getByTestId("stage-chat"));
    await userEvent.click(await screen.findByRole("option", { name: /gpt-5\.5/ }));

    await userEvent.click(await screen.findByRole("button", { name: /^save$/i }));
    expect(await screen.findByText(/apply model changes/i)).toBeInTheDocument();
    expect(put).not.toHaveBeenCalled();

    await waitFor(() => expect(screen.getByRole("button", { name: /apply/i })).not.toBeDisabled());
    await userEvent.click(screen.getByRole("button", { name: /apply/i }));
    await waitFor(() => expect(put).toHaveBeenCalledWith("b1", expect.objectContaining({ chat: "openai/gpt-5.5" })));
  });

  // --- Auto-write toggle (MCP) — same contract as before, now living in Settings. ----------------
  it("auto-write is OFF by default and enabling needs a confirm modal naming the risk", async () => {
    const setAW = vi.spyOn(client, "setBrainAutoWrite").mockResolvedValue({ auto_write: true } as never);
    wrap();
    const toggle = await screen.findByRole("switch", { name: /without review/i });
    expect(toggle).toHaveAttribute("aria-checked", "false");

    await userEvent.click(toggle);
    expect(await screen.findByText(/without your review/i)).toBeInTheDocument();
    expect(setAW).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: /enable auto-write/i }));
    await waitFor(() => expect(setAW).toHaveBeenCalledWith("b1", true));
  });

  it("auto-write ON: toggle is checked and turning it OFF persists directly (no modal)", async () => {
    const setAW = vi.spyOn(client, "setBrainAutoWrite").mockResolvedValue({ auto_write: false } as never);
    wrap({ ...BRAIN, auto_write: true });
    const toggle = await screen.findByRole("switch", { name: /without review/i });
    expect(toggle).toHaveAttribute("aria-checked", "true");

    await userEvent.click(toggle);
    expect(screen.queryByText(/without your review/i)).not.toBeInTheDocument();
    await waitFor(() => expect(setAW).toHaveBeenCalledWith("b1", false));
  });

  // --- Per-stage model-editing owner-share control + sharee gating ---------------------------

  it("byte-identical single-user (auth OFF): the Customize picker is editable and NO models-share toggle", async () => {
    // Auth is OFF by default (the beforeEach mock) → an owner/solo/none-mode user: brain.shared is
    // false/absent → canEdit is always true; the owner toggle is AuthGate-hidden. This is the
    // byte-identical single-user path — the gate never touches a self-hoster.
    wrap();
    const customize = await screen.findByRole("button", { name: /customize/i });
    expect(customize).not.toBeDisabled();
    expect(screen.queryByRole("switch", { name: /change the models/i })).not.toBeInTheDocument();
  });

  it("owner (auth ON, brain NOT shared): shows the owner-only models-share toggle + Customize editable", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc", group_sharing: false } as never);
    wrap(); // BRAIN has no `shared` → owned by the caller
    const toggle = await screen.findByRole("switch", { name: /change the models/i });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(await screen.findByRole("button", { name: /customize/i })).not.toBeDisabled();
  });

  it("flipping the owner models-share toggle calls setBrainModelsShared", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc", group_sharing: false } as never);
    const setMS = vi.spyOn(client, "setBrainModelsShared").mockResolvedValue({ models_shared: true } as never);
    wrap();
    await userEvent.click(await screen.findByRole("switch", { name: /change the models/i }));
    await waitFor(() => expect(setMS).toHaveBeenCalledWith("b1", true));
  });

  it("blocked sharee (shared brain, models_shared OFF): Customize disabled + a hint, no owner toggle", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc", group_sharing: false } as never);
    wrap({ ...BRAIN, shared: true, models_shared: false });
    const customize = await screen.findByRole("button", { name: /customize/i });
    expect(customize).toBeDisabled();
    // a calm hint explains the owner controls this — never an error
    expect(screen.getByText(/managed by the brain's/i)).toBeInTheDocument();
    // the owner-only toggle is hidden for a shared-to-me brain
    expect(screen.queryByRole("switch", { name: /change the models/i })).not.toBeInTheDocument();
  });

  it("permitted sharee (shared brain, models_shared ON): Customize is editable, still no owner toggle", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc", group_sharing: false } as never);
    wrap({ ...BRAIN, shared: true, models_shared: true });
    expect(await screen.findByRole("button", { name: /customize/i })).not.toBeDisabled();
    expect(screen.queryByRole("switch", { name: /change the models/i })).not.toBeInTheDocument();
  });

  it("Usage section renders the TOKEN-based meter — a guiding estimate, not a rough guess", async () => {
    // The engine now records token usage into usage_events, so the OSS meter shows a REAL token-based
    // estimate via the shared price map — the SAME solid-border "guiding estimate" framing as managed
    // (never the old count-derived "rough guess"). Instance-level: getInstanceUsage() (no brain arg).
    vi.spyOn(client, "getInstanceUsage").mockResolvedValue({
      questions: 42,
      documents: 7,
      period: "month",
      estimate_usd_low: 0.12,
      estimate_usd_high: 0.34,
      estimate_label: "Estimated cost — a guiding estimate from public list prices, not a bill.",
    } as never);
    wrap();
    const meter = await screen.findByTestId("usage-meter");
    expect(meter).toBeInTheDocument();
    // The $ estimate renders in the guiding-estimate framing; the hedged "rough guess" framing is gone.
    expect(await screen.findByTestId("usage-estimate")).toBeInTheDocument();
    expect(within(meter).getByText(/\(guiding estimate\)/i)).toBeInTheDocument();
    expect(within(meter).queryByText(/rough guess/i)).not.toBeInTheDocument();
    expect(within(meter).getByText("42")).toBeInTheDocument();
  });

  it("HIDES the instance Usage meter under the managed edition (never a 403'd/empty meter)", async () => {
    // The instance /usage endpoint is owner-only + instance-wide, so it 403s for a non-owner. Seam B hides
    // the Usage section under a managed-hosted edition; usage is surfaced elsewhere there. A getInstanceUsage
    // spy proves the meter would render if shown — so its absence is the gate working, not a load failure.
    vi.spyOn(client, "getInstanceUsage").mockResolvedValue({
      questions: 42, documents: 7, period: "month",
      estimate_usd_low: 0.12, estimate_usd_high: 0.34, estimate_label: "guiding estimate",
    } as never);

    // TEETH: first prove the meter genuinely renders under a self-hosted edition — so its ABSENCE below
    // is the managed gate working, not the meter having been removed entirely or failing to load.
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" } as never);
    const selfHosted = wrap();
    expect(await screen.findByTestId("usage-meter")).toBeInTheDocument();
    selfHosted.unmount();

    // Now under managed: the tab still renders (models summary loads), but once the edition query resolves
    // to managed the Usage section + meter are GONE (useHostingEdition falls back to self-hosted while
    // loading — like the LocationBadge — so the section may briefly show, then unmounts under managed).
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "managed" } as never);
    wrap();
    await screen.findByTestId("models-saved-summary");
    await waitFor(() => expect(screen.queryByTestId("usage-meter")).not.toBeInTheDocument());
    expect(screen.queryByRole("heading", { name: /^usage$/i })).not.toBeInTheDocument();
  });

  it("SHOWS the instance Usage meter for a non-managed edition (byte-identical self-host)", async () => {
    vi.spyOn(client, "getInstanceUsage").mockResolvedValue({
      questions: 42, documents: 7, period: "month",
      estimate_usd_low: 0.12, estimate_usd_high: 0.34, estimate_label: "guiding estimate",
    } as never);
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "self-hosted" } as never);
    wrap();
    expect(await screen.findByTestId("usage-meter")).toBeInTheDocument();
  });

  // --- Export brain (owner-only) — ONE sleek "Export" menu-button → a dropdown of downloads --------
  // Owner-only via the SAME owner signal the tab's other owner-only affordances use: brain.shared
  // === false ⇒ owner / none-mode / solo. Clicking Export always hands the user a FILE on their
  // device (never a server-folder write): "Everything — .zip" (authed fetch → downloadBlob) and the
  // secondary "Just the knowledge graph — JSON-LD (RDF)" (unchanged format=jsonld path).

  it("owner: the Export section is one intro line + a single Export menu-button (no wall of copy)", async () => {
    wrap(); // BRAIN has no `shared` ⇒ owner / none-mode
    expect(await screen.findByText(/take it anywhere/i)).toBeInTheDocument();
    // A SINGLE export control (the menu trigger) — not the old two-button layout.
    const controls = screen.getAllByRole("button", { name: /^export$/i });
    expect(controls).toHaveLength(1);
    // The old on-disk-bundle / server-folder language is gone.
    expect(screen.queryByText(/on-disk bundle|server folder|folder on the server/i)).not.toBeInTheDocument();
  });

  it("owner-only Export: the Export control is NOT shown for a brain shared TO me (non-owner)", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc", group_sharing: false } as never);
    wrap({ ...BRAIN, shared: true }); // shared === true ⇒ owned by someone else (non-owner)
    // Let the tab fully settle (the models summary is the last async section to render).
    await screen.findByTestId("models-saved-summary");
    expect(screen.queryByRole("button", { name: /export/i })).not.toBeInTheDocument();
  });

  it("owner: clicking Export opens a dropdown with the .zip + JSON-LD options", async () => {
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: /^export$/i }));
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /everything/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /json-?ld|rdf/i })).toBeInTheDocument();
  });

  it("owner: picking 'Everything — .zip' fetches the zip and downloads <brain>.zip", async () => {
    const zip = vi.spyOn(client, "downloadBrainZip").mockResolvedValue(new Blob(["zip"]) as never);
    const dl = vi.spyOn(download, "downloadBlob").mockImplementation(() => {});
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: /^export$/i }));
    await user.click(await screen.findByRole("menuitem", { name: /everything/i }));
    await waitFor(() => expect(zip).toHaveBeenCalledWith("b1"));
    // Downloads to the user's device as "<brain>.zip" (slugified brain name) — never a server folder.
    await waitFor(() => expect(dl).toHaveBeenCalledWith(expect.any(Blob), "research.zip"));
    // Subtle success toast, with NO "server folder" language.
    await waitFor(() => expect(__getToasts().some((t) => /research\.zip/i.test(t.text))).toBe(true));
    expect(__getToasts().some((t) => /folder/i.test(t.text))).toBe(false);
  });

  it("owner: the .zip export shows a 'Preparing…' state (control disabled) while zipping", async () => {
    let resolveZip!: (b: Blob) => void;
    const pending = new Promise<Blob>((res) => { resolveZip = res; });
    vi.spyOn(client, "downloadBrainZip").mockReturnValue(pending as never);
    vi.spyOn(download, "downloadBlob").mockImplementation(() => {});
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: /^export$/i }));
    await user.click(await screen.findByRole("menuitem", { name: /everything/i }));
    // While the server zips, the control reads "Preparing…" and is disabled.
    const preparing = await screen.findByRole("button", { name: /preparing/i });
    expect(preparing).toBeDisabled();
    resolveZip(new Blob(["zip"]));
    await waitFor(() => expect(screen.getByRole("button", { name: /^export$/i })).toBeInTheDocument());
  });

  it("owner: a failed .zip export shows a clear inline message AND a toast", async () => {
    vi.spyOn(client, "downloadBrainZip").mockRejectedValue(new Error("API 500: boom"));
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: /^export$/i }));
    await user.click(await screen.findByRole("menuitem", { name: /everything/i }));
    // A clear inline alert (not tiny red text) AND a toast.
    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't|export failed/i);
    await waitFor(() => expect(__getToasts().length).toBeGreaterThan(0));
  });

  // --- JSON-LD / RDF secondary option (owner-only, same gate) — behavior UNCHANGED ------------

  it("owner-only: the JSON-LD option is NOT shown for a brain shared TO me (non-owner)", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc", group_sharing: false } as never);
    wrap({ ...BRAIN, shared: true }); // shared === true ⇒ owned by someone else (non-owner)
    await screen.findByTestId("models-saved-summary"); // let the tab fully settle
    expect(screen.queryByRole("button", { name: /export/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/json-?ld|rdf/i)).not.toBeInTheDocument();
  });

  it("owner: picking the JSON-LD option issues the export request with format=jsonld", async () => {
    const exp = vi.spyOn(client, "exportBrain").mockResolvedValue({ "@context": {}, "@graph": [] } as never);
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: /^export$/i }));
    await user.click(await screen.findByRole("menuitem", { name: /json-?ld|rdf/i }));
    await waitFor(() => expect(exp).toHaveBeenCalledWith("b1", "jsonld"));
  });

  // --- OKF bundle: the third owner-only option (same gate) — a strictly-conformant, portable wiki -
  // Downloads <brain>-okf.zip via the authed fetch (downloadBrainOkfZip → downloadBlob), mirroring
  // the "Everything — .zip" path. Owner-only server-side (a non-owner → 403); the whole Export
  // section is already gated on brain.shared, so no extra front-end gating.

  it("owner: picking the OKF bundle fetches the OKF zip and downloads <brain>-okf.zip", async () => {
    const okf = vi.spyOn(client, "downloadBrainOkfZip").mockResolvedValue(new Blob(["okf"]) as never);
    const dl = vi.spyOn(download, "downloadBlob").mockImplementation(() => {});
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: /^export$/i }));
    await user.click(await screen.findByRole("menuitem", { name: /open knowledge format/i }));
    await waitFor(() => expect(okf).toHaveBeenCalledWith("b1"));
    // Downloads to the user's device as "<brain>-okf.zip" (slugified brain name).
    await waitFor(() => expect(dl).toHaveBeenCalledWith(expect.any(Blob), expect.stringContaining("-okf.zip")));
    // Subtle success toast naming the file.
    await waitFor(() => expect(__getToasts().some((t) => /research-okf\.zip/i.test(t.text))).toBe(true));
  });

  // --- Danger zone: owner-only delete with type-the-name confirm (decision B) ---------------------
  // Gated on the SAME owner signal as Export (brain.shared === false ⇒ owner / none-mode / solo), so
  // a shared/non-owner user never sees it. Delete is irreversible, so it's behind a type-the-brain-
  // name confirm; on success it drops the ["brains"] cache and navigates Home; a failure surfaces an
  // error without navigating (no stuck spinner). Backend DELETE /brains/{id} is owner-only too.

  // A location probe + a non-root start route, so a post-delete navigate("/") is observable.
  function LocationProbe() {
    const loc = useLocation();
    return <div data-testid="loc">{loc.pathname}</div>;
  }
  function wrapDanger(brain: Brain = BRAIN) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <QueryClientProvider client={qc}>
        <TooltipProvider>
          <BrainProvider>
            <MemoryRouter initialEntries={["/brains/b1?tab=settings"]}>
              <LocationProbe />
              <SettingsTab brain={brain} />
            </MemoryRouter>
          </BrainProvider>
        </TooltipProvider>
      </QueryClientProvider>,
    );
  }

  it("owner (brain NOT shared): the Danger zone + Delete brain action renders", async () => {
    wrapDanger(); // BRAIN has no `shared` ⇒ owner / none-mode / solo
    expect(await screen.findByText(/danger zone/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /delete brain/i })).toBeInTheDocument();
  });

  it("non-owner: the Danger zone is ABSENT for a brain shared TO me", async () => {
    vi.spyOn(authApi, "getAuthConfig").mockResolvedValue({ auth_enabled: true, mode: "oidc", group_sharing: false } as never);
    wrapDanger({ ...BRAIN, shared: true }); // shared === true ⇒ owned by someone else
    await screen.findByTestId("models-saved-summary"); // let the tab fully settle
    expect(screen.queryByText(/danger zone/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete brain/i })).not.toBeInTheDocument();
  });

  it("Delete stays DISABLED until the exact brain name is typed, then enables (trimmed, case-sensitive)", async () => {
    wrapDanger();
    await userEvent.click(await screen.findByRole("button", { name: /delete brain/i }));
    const dialog = await screen.findByRole("dialog");
    const confirm = within(dialog).getByRole("button", { name: /delete brain/i });
    const input = within(dialog).getByRole("textbox");

    expect(confirm).toBeDisabled();                 // blank
    await userEvent.type(input, "Resear");
    expect(confirm).toBeDisabled();                 // partial
    await userEvent.type(input, "ch");
    expect(confirm).not.toBeDisabled();             // exact "Research" → armed

    await userEvent.clear(input);
    await userEvent.type(input, "research");        // wrong case
    expect(confirm).toBeDisabled();

    await userEvent.clear(input);
    await userEvent.type(input, "  Research  ");     // trimmed match
    expect(confirm).not.toBeDisabled();
  });

  it("confirming (correct name) calls deleteBrain and navigates Home", async () => {
    const del = vi.spyOn(client, "deleteBrain").mockResolvedValue(undefined as never);
    wrapDanger();
    expect(screen.getByTestId("loc")).toHaveTextContent("/brains/b1");

    await userEvent.click(await screen.findByRole("button", { name: /delete brain/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox"), "Research");
    await userEvent.click(within(dialog).getByRole("button", { name: /delete brain/i }));

    await waitFor(() => expect(del).toHaveBeenCalledWith("b1"));
    await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("/"));
  });

  it("a delete FAILURE surfaces an error and does NOT navigate", async () => {
    vi.spyOn(client, "deleteBrain").mockRejectedValue(new Error("API 500: boom"));
    wrapDanger();

    await userEvent.click(await screen.findByRole("button", { name: /delete brain/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox"), "Research");
    await userEvent.click(within(dialog).getByRole("button", { name: /delete brain/i }));

    // inline reason appears; a danger toast fires; and we stayed put (no navigate).
    expect(await screen.findByText(/couldn't delete this brain/i)).toBeInTheDocument();
    await waitFor(() => expect(__getToasts().some((t) => t.tone === "danger")).toBe(true));
    expect(screen.getByTestId("loc").textContent).toBe("/brains/b1");
  });

  it("owner: Escape closes the export dropdown", async () => {
    const user = userEvent.setup();
    wrap();
    await user.click(await screen.findByRole("button", { name: /^export$/i }));
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  });
});
