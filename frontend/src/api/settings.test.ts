import { describe, expect, it, vi, afterEach } from "vitest";
import { getSettings, putSettings, getCatalog, validateProvider,
         getBrainModels, putBrainModels, providerOf } from "./settings";
import { __resetCsrfCacheForTests } from "./client";

function mockFetch(json: unknown, ok = true) {
  // Writes lazily probe GET /api/auth/csrf first; route that to an empty token so the mock body is
  // what the API call under test sees.
  return vi.fn().mockImplementation((url: string) =>
    Promise.resolve(
      typeof url === "string" && url.endsWith("/auth/csrf")
        ? { ok: true, status: 200, json: async () => ({ csrf: "" }) }
        : { ok, status: ok ? 200 : 400, json: async () => json },
    ));
}

// Calls excluding the /auth/csrf pre-fetch, so write assertions are stable regardless of it.
function apiCalls(f: ReturnType<typeof vi.fn>) {
  return f.mock.calls.filter((c) => !(typeof c[0] === "string" && c[0].endsWith("/auth/csrf")));
}

afterEach(() => { vi.restoreAllMocks(); __resetCsrfCacheForTests(); });

describe("settings api", () => {
  it("getSettings GETs /settings", async () => {
    const f = mockFetch({ llm_provider: "bedrock", openai_api_key_set: false });
    vi.stubGlobal("fetch", f);
    const s = await getSettings();
    expect(s.llm_provider).toBe("bedrock");
    expect(f.mock.calls[0][0]).toMatch(/\/settings$/);
  });

  it("getSettings surfaces the owner-only model_allowed_prefixes when present", async () => {
    const f = mockFetch({ llm_provider: "bedrock", openai_api_key_set: false,
                          model_allowed_prefixes: ["bedrock/", "local/"] });
    vi.stubGlobal("fetch", f);
    const s = await getSettings();
    expect(s.model_allowed_prefixes).toEqual(["bedrock/", "local/"]);
  });

  it("putSettings PUTs the body", async () => {
    const f = mockFetch({ llm_provider: "openai", openai_api_key_set: true });
    vi.stubGlobal("fetch", f);
    await putSettings({ llm_provider: "openai", openai_api_key: "sk-x" });
    const init = apiCalls(f)[0][1];
    expect(init.method).toBe("PUT");
    expect(JSON.parse(init.body)).toMatchObject({ llm_provider: "openai" });
  });

  it("getCatalog passes the provider query", async () => {
    const f = mockFetch({ chat: [{ id: "openai/gpt-5.5", label: "gpt-5.5", is_default: true }], embed: [] });
    vi.stubGlobal("fetch", f);
    const cat = await getCatalog("openai");
    expect(cat.chat[0].id).toBe("openai/gpt-5.5");
    expect(f.mock.calls[0][0]).toMatch(/\/models\/catalog\?provider=openai$/);
  });

  it("getCatalog with no arg requests the union catalog (no provider query param)", async () => {
    const f = mockFetch({ chat: [], embed: [] });
    vi.stubGlobal("fetch", f);
    await getCatalog();
    const url = f.mock.calls[0][0] as string;
    expect(url).toMatch(/\/models\/catalog$/);
    expect(url).not.toMatch(/provider=/);
  });

  it("validateProvider POSTs and returns ok/message", async () => {
    const f = mockFetch({ ok: true, message: "Connected — reachable." });
    vi.stubGlobal("fetch", f);
    const r = await validateProvider({ provider: "openai", model: "openai/gpt-5.5", mode: "chat",
                                       openai_api_key: "sk-x" });
    expect(r.ok).toBe(true);
  });

  it("providerOf derives the provider from a model id (mirrors the backend)", () => {
    expect(providerOf("bedrock/us.anthropic.claude-opus-4-8")).toBe("bedrock");
    expect(providerOf("openai/gpt-5.5")).toBe("openai");
    expect(providerOf("ollama_chat/qwen3:32b")).toBe("ollama"); // chat variant collapses to ollama
    expect(providerOf("gpt-5.5")).toBe("openai");               // bare id → openai default
    expect(providerOf("")).toBe("");                            // empty → empty
  });

  it("getBrainModels / putBrainModels hit the brain models route", async () => {
    const f = mockFetch({
      stages: { chat: { model: "bedrock/x", provider: "bedrock" } },
      embedder: { model: "bedrock/titan", provider: "bedrock", dim: 1024 } });
    vi.stubGlobal("fetch", f);
    const m = await getBrainModels("b1");
    expect(m.stages.chat.model).toBe("bedrock/x");
    await putBrainModels("b1", { chat: "openai/gpt-5.5" });
    const init = apiCalls(f)[1][1];
    expect(init.method).toBe("PUT");
    expect(JSON.parse(init.body)).toMatchObject({ overrides: { chat: "openai/gpt-5.5" } });
  });
});
