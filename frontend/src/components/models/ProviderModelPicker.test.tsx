import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import { ProviderModelPicker } from "./ProviderModelPicker";
import * as settingsApi from "../../api/settings";

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

// Union catalog: chat options from TWO providers (the mix-and-match core).
const UNION = {
  describe: [{ id: "ollama_chat/qwen3:8b", label: "qwen3:8b", is_default: true, provider: "ollama" }],
  extract:  [{ id: "openai/gpt-5.5", label: "gpt-5.5", is_default: true, provider: "openai" }],
  reconcile:[{ id: "openai/gpt-5.5", label: "gpt-5.5", is_default: true, provider: "openai" }],
  chat: [
    { id: "bedrock/us.anthropic.claude-opus-4-8", label: "claude-opus-4-8", is_default: true, provider: "bedrock", context_window: 200000, supports_tools: true },
    { id: "openai/gpt-5.5", label: "gpt-5.5", is_default: false, provider: "openai" },
  ],
  embed: [{ id: "bedrock/amazon.titan-embed-text-v2:0", label: "titan-embed-text-v2:0", is_default: true, provider: "bedrock", dim: 1024 }],
  reranker: [
    { id: "", label: "None (off)", is_default: true, provider: "" },
    { id: "local/ms-marco-MiniLM-L-12-v2", label: "ms-marco-MiniLM-L-12-v2 (local)", is_default: false, provider: "local" },
    { id: "bedrock/cohere.rerank-v3-5:0", label: "cohere.rerank-v3-5:0", is_default: false, provider: "bedrock" },
  ],
};

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(settingsApi, "getCatalog").mockResolvedValue(UNION as never);
});

describe("ProviderModelPicker (per-stage, provider-aware)", () => {
  it("renders a per-stage dropdown showing the current model with a provider badge", async () => {
    wrap(<ProviderModelPicker scope="instance"
            models={{ chat: "bedrock/us.anthropic.claude-opus-4-8" }} onChange={() => {}} />);
    await waitFor(() => expect(screen.getAllByText(/claude-opus-4-8/).length).toBeGreaterThan(0));
    // the chat row carries a Bedrock badge (tooltip = full name)
    expect(screen.getAllByTitle("Bedrock").length).toBeGreaterThan(0);
  });

  it("lets a stage pick a model from a DIFFERENT provider (mix-and-match)", async () => {
    const onChange = vi.fn();
    wrap(<ProviderModelPicker scope="instance"
            models={{ chat: "bedrock/us.anthropic.claude-opus-4-8" }} onChange={onChange} />);
    await waitFor(() => expect(screen.getAllByText(/claude-opus-4-8/).length).toBeGreaterThan(0));
    // open the chat dropdown and choose the OpenAI option
    const chatTrigger = screen.getByTestId("stage-chat");
    await userEvent.click(chatTrigger);
    await userEvent.click(await screen.findByRole("option", { name: /gpt-5\.5/ }));
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ models: expect.objectContaining({ chat: "openai/gpt-5.5" }) }));
  });

  it("expands a stage row to reveal metadata + a custom model-id field", async () => {
    wrap(<ProviderModelPicker scope="instance"
            models={{ chat: "bedrock/us.anthropic.claude-opus-4-8" }} onChange={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("stage-chat")).toBeInTheDocument());
    await userEvent.click(screen.getByTestId("expand-chat"));
    expect(await screen.findByPlaceholderText(/provider\/model/i)).toBeInTheDocument();
  });

  it("typing a custom model id emits it via onChange", async () => {
    const onChange = vi.fn();
    wrap(<ProviderModelPicker scope="instance" models={{ chat: "openai/gpt-5.5" }} onChange={onChange} />);
    await waitFor(() => expect(screen.getByTestId("expand-chat")).toBeInTheDocument());
    await userEvent.click(screen.getByTestId("expand-chat"));
    const input = await screen.findByPlaceholderText(/provider\/model/i);
    await userEvent.clear(input);
    await userEvent.type(input, "ollama_chat/llama4");
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ models: expect.objectContaining({ chat: "ollama_chat/llama4" }) }));
  });

  it("at brain scope the embedder is read-only with a re-embed hint", async () => {
    wrap(<ProviderModelPicker scope="brain"
            models={{ embed: "bedrock/amazon.titan-embed-text-v2:0" }} onChange={() => {}} />);
    await waitFor(() => expect(screen.getByText(/titan-embed-text-v2:0/)).toBeInTheDocument());
    expect(screen.getByText(/re-embed/i)).toBeInTheDocument();
    expect(screen.queryByTestId("stage-embed")).not.toBeInTheDocument(); // no editable embed dropdown
  });

  it("renders an editable reranker control at brain scope (None default)", async () => {
    wrap(<ProviderModelPicker scope="brain" models={{ reranker: "" }} onChange={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("stage-reranker")).toBeInTheDocument());
  });

  it("selecting a reranker model emits its real id via onChange", async () => {
    const onChange = vi.fn();
    wrap(<ProviderModelPicker scope="brain" models={{ reranker: "" }} onChange={onChange} />);
    await waitFor(() => expect(screen.getByTestId("stage-reranker")).toBeInTheDocument());
    await userEvent.click(screen.getByTestId("stage-reranker"));
    await userEvent.click(await screen.findByRole("option", { name: /cohere\.rerank-v3-5/ }));
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ models: expect.objectContaining({ reranker: "bedrock/cohere.rerank-v3-5:0" }) }));
  });

  it("selecting None emits empty string (off) on the wire", async () => {
    const onChange = vi.fn();
    wrap(<ProviderModelPicker scope="brain" models={{ reranker: "bedrock/cohere.rerank-v3-5:0" }} onChange={onChange} />);
    await waitFor(() => expect(screen.getByTestId("stage-reranker")).toBeInTheDocument());
    await userEvent.click(screen.getByTestId("stage-reranker"));
    await userEvent.click(await screen.findByRole("option", { name: /none \(off\)/i }));
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ models: expect.objectContaining({ reranker: "" }) }));
  });

  it("shows the 're-index' note next to the embedder (pinned per brain)", async () => {
    wrap(<ProviderModelPicker scope="instance" models={{}} onChange={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("stage-embed")).toBeInTheDocument());
    expect(screen.getByText(/re-?index/i)).toBeInTheDocument();
  });
});

// The Anthropic no-embedder prompt. When there's no usable embedder (empty models.embed AND no
// catalog default — exactly the Anthropic case), the picker must PROMPT with the two choices instead
// of showing a silent blank dropdown.
const ANTHROPIC_UNION_NO_DEFAULT = {
  describe: [], extract: [], reconcile: [],
  chat: [{ id: "anthropic/claude-opus-4-8", label: "claude-opus-4-8", is_default: true, provider: "anthropic" }],
  // Anthropic embed options — NONE is a default (Anthropic has no embeddings API), plus the local option.
  embed: [
    { id: "voyage/voyage-3.5", label: "voyage-3.5", is_default: false, provider: "anthropic" },
    { id: "openai/text-embedding-3-small", label: "text-embedding-3-small", is_default: false, provider: "anthropic" },
    { id: "local/bge-small-en-v1.5", label: "bge-small-en-v1.5", is_default: false, provider: "local" },
  ],
  reranker: [{ id: "", label: "None (off)", is_default: true, provider: "" }],
};

describe("ProviderModelPicker — no-embedder prompt (Anthropic)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(settingsApi, "getCatalog").mockResolvedValue(ANTHROPIC_UNION_NO_DEFAULT as never);
  });

  it("prompts to choose an embedder when none is resolvable", async () => {
    wrap(<ProviderModelPicker scope="instance" models={{ embed: "" }} onChange={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("embed-needed-prompt")).toBeInTheDocument());
    expect(screen.getByTestId("embed-needed-prompt")).toHaveTextContent(/embedd/i);
  });

  it("offers a near-1-click 'use the local embedder' action when the local option exists", async () => {
    const onChange = vi.fn();
    wrap(<ProviderModelPicker scope="instance" models={{ embed: "" }} onChange={onChange} />);
    await waitFor(() => expect(screen.getByTestId("use-local-embedder")).toBeInTheDocument());
    await userEvent.click(screen.getByTestId("use-local-embedder"));
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ models: expect.objectContaining({ embed: "local/bge-small-en-v1.5" }) }));
  });

  it("no prompt once an embedder IS selected", async () => {
    wrap(<ProviderModelPicker scope="instance" models={{ embed: "voyage/voyage-3.5" }} onChange={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("stage-embed")).toBeInTheDocument());
    expect(screen.queryByTestId("embed-needed-prompt")).not.toBeInTheDocument();
  });
});
