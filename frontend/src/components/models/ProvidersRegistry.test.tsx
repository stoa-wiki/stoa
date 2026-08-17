import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ProvidersRegistry } from "./ProvidersRegistry";
import * as settingsApi from "../../api/settings";

beforeEach(() => vi.restoreAllMocks());

const SETTINGS = {
  llm_provider: "bedrock", ollama_base_url: "", aws_region: "us-west-2",
  model_describe: "", model_extract: "", model_reconcile: "", model_chat: "", model_embed: "",
  model_reranker: "",
  openai_api_key_set: true, anthropic_api_key_set: false, google_api_key_set: false, bedrock_api_key_set: false,
};

describe("ProvidersRegistry — earned status", () => {
  it("an unconfigured (empty-URL) Ollama is NOT shown configured", () => {
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={() => {}} />);
    expect(screen.getByTestId("provider-status-ollama")).toHaveTextContent(/not configured/i);
    expect(screen.getByTestId("provider-status-ollama")).not.toHaveTextContent(/connected/i);
  });

  it("a configured provider shows amber 'Not tested' until a probe succeeds", () => {
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={() => {}} />);
    expect(screen.getByTestId("provider-status-openai")).toHaveTextContent(/not tested/i);
    expect(screen.getByTestId("provider-status-openai")).not.toHaveTextContent(/connected/i);
  });

  it("green 'Connected' appears only after a successful Verify", async () => {
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({
      chat: [{ id: "openai/gpt-5.5", label: "gpt-5.5", is_default: true, provider: "openai" }], embed: [],
    } as never);
    vi.spyOn(settingsApi, "validateProvider").mockResolvedValue({ ok: true, message: "Connected — reachable." });
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={() => {}} />);
    await userEvent.click(screen.getByTestId("verify-openai"));
    await waitFor(() => expect(screen.getByTestId("provider-status-openai")).toHaveTextContent(/connected/i));
  });

  it("Verify probes the provider's catalog default (no hardcoded id)", async () => {
    const cat = vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({
      chat: [{ id: "openai/gpt-5.5", label: "gpt-5.5", is_default: true, provider: "openai" }], embed: [],
    } as never);
    const spy = vi.spyOn(settingsApi, "validateProvider").mockResolvedValue({ ok: true, message: "Connected — reachable." });
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={() => {}} />);
    await userEvent.click(screen.getByTestId("verify-openai"));
    expect(cat).toHaveBeenCalledWith("openai");
    expect(spy).toHaveBeenCalledWith(expect.objectContaining({ model: "openai/gpt-5.5", provider: "openai" }));
  });

  it("a failed probe shows 'Can't connect' + the backend message", async () => {
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({
      chat: [{ id: "openai/gpt-5.5", label: "gpt-5.5", is_default: true, provider: "openai" }], embed: [],
    } as never);
    vi.spyOn(settingsApi, "validateProvider")
      .mockResolvedValue({ ok: false, message: "provider rejected the credentials — check the API key." });
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={() => {}} />);
    await userEvent.click(screen.getByTestId("verify-openai"));
    await waitFor(() => expect(screen.getByTestId("provider-status-openai")).toHaveTextContent(/can.?t connect/i));
    expect(await screen.findByText(/rejected the credentials/i)).toBeInTheDocument();
  });

  it("editing a key bubbles up via onCredsChange", async () => {
    const onCreds = vi.fn();
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={onCreds} />);
    await userEvent.click(screen.getByTestId("add-anthropic"));
    await userEvent.type(screen.getByLabelText(/anthropic api key/i), "test-anthropic-key");
    expect(onCreds).toHaveBeenCalledWith(expect.objectContaining({ anthropic_api_key: expect.any(String) }));
  });

  it("Google renders as an API-key provider: unconfigured, then reveals + bubbles up its key", async () => {
    const onCreds = vi.fn();
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={onCreds} />);
    // google_api_key_set is false → shows "not configured — add".
    expect(screen.getByTestId("provider-status-google")).toHaveTextContent(/not configured/i);
    await userEvent.click(screen.getByTestId("add-google"));
    await userEvent.type(screen.getByLabelText(/google api key/i), "test-google-key");
    expect(onCreds).toHaveBeenCalledWith(expect.objectContaining({ google_api_key: expect.any(String) }));
  });

  it("a configured Google (google_api_key_set) shows amber 'Not tested' until a probe succeeds", () => {
    const configured = { ...SETTINGS, google_api_key_set: true };
    render(<ProvidersRegistry settings={configured as never} onCredsChange={() => {}} />);
    expect(screen.getByTestId("provider-status-google")).toHaveTextContent(/not tested/i);
    expect(screen.getByTestId("provider-status-google")).not.toHaveTextContent(/connected/i);
  });

  it("editing the Ollama URL after green drops it back to amber", async () => {
    const configured = { ...SETTINGS, ollama_base_url: "http://gpu-box:11434" };
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({ chat: [], embed: [] } as never);
    vi.spyOn(settingsApi, "validateProvider")
      .mockResolvedValue({ ok: true, message: "Connected — 2 models available.", models: ["qwen3:32b", "llama4"] });
    render(<ProvidersRegistry settings={configured as never} baseUrl="http://gpu-box:11434" onCredsChange={() => {}} />);
    await userEvent.click(screen.getByTestId("verify-ollama"));
    await waitFor(() => expect(screen.getByTestId("provider-status-ollama")).toHaveTextContent(/connected/i));
    expect(screen.getByText(/qwen3:32b/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/ollama server url/i), "9");
    expect(screen.getByTestId("provider-status-ollama")).toHaveTextContent(/not tested/i);
  });

  it("editing a paid provider's key after green drops it back to amber", async () => {
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({
      chat: [{ id: "openai/gpt-5.5", label: "gpt-5.5", is_default: true, provider: "openai" }], embed: [],
    } as never);
    vi.spyOn(settingsApi, "validateProvider").mockResolvedValue({ ok: true, message: "Connected — reachable." });
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={() => {}} />);
    await userEvent.click(screen.getByTestId("verify-openai"));
    await waitFor(() => expect(screen.getByTestId("provider-status-openai")).toHaveTextContent(/connected/i));
    await userEvent.type(screen.getByLabelText(/openai api key/i), "x");
    expect(screen.getByTestId("provider-status-openai")).toHaveTextContent(/not tested/i);
  });

  it("does NOT auto-probe paid providers on mount", async () => {
    const probe = vi.spyOn(settingsApi, "validateProvider").mockResolvedValue({ ok: true, message: "x" });
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({ chat: [], embed: [] } as never);
    // openai key is set (configured) + bedrock has a region — neither should be auto-probed.
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={() => {}} />);
    await new Promise((r) => setTimeout(r, 0));
    expect(probe).not.toHaveBeenCalledWith(expect.objectContaining({ provider: "openai" }));
    expect(probe).not.toHaveBeenCalledWith(expect.objectContaining({ provider: "bedrock" }));
  });

  it("auto-probes a configured Ollama on mount (no click)", async () => {
    const configured = { ...SETTINGS, ollama_base_url: "http://gpu-box:11434" };
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({ chat: [], embed: [] } as never);
    const probe = vi.spyOn(settingsApi, "validateProvider")
      .mockResolvedValue({ ok: true, message: "Connected — 1 models available.", models: ["qwen3:8b"] });
    render(<ProvidersRegistry settings={configured as never} baseUrl="http://gpu-box:11434" onCredsChange={() => {}} />);
    await waitFor(() => expect(probe).toHaveBeenCalledWith(expect.objectContaining({ provider: "ollama" })));
    await waitFor(() => expect(screen.getByTestId("provider-status-ollama")).toHaveTextContent(/connected/i));
  });

  it("does NOT auto-probe an unconfigured Ollama", async () => {
    const probe = vi.spyOn(settingsApi, "validateProvider").mockResolvedValue({ ok: true, message: "x" });
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue({ chat: [], embed: [] } as never);
    render(<ProvidersRegistry settings={SETTINGS as never} onCredsChange={() => {}} />);
    await new Promise((r) => setTimeout(r, 0));
    expect(probe).not.toHaveBeenCalledWith(expect.objectContaining({ provider: "ollama" }));
  });
});
