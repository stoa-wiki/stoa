import { describe, it, expect, vi, beforeEach } from "vitest";
import { getAuthConfig, listTokens, createToken } from "./auth";
import { __resetCsrfCacheForTests } from "./client";

function mockFetchOnce(body: unknown, ok = true, status = 200) {
  // Writes lazily probe GET /api/auth/csrf first; route it to an empty token.
  return vi.fn().mockImplementation((url: string) =>
    Promise.resolve(
      typeof url === "string" && url.endsWith("/auth/csrf")
        ? { ok: true, status: 200, json: async () => ({ csrf: "" }) }
        : { ok, status, json: async () => body },
    ));
}
function apiCalls(f: ReturnType<typeof vi.fn>) {
  return f.mock.calls.filter((c) => !(typeof c[0] === "string" && c[0].endsWith("/auth/csrf")));
}
beforeEach(() => { vi.restoreAllMocks(); __resetCsrfCacheForTests(); });

describe("auth api", () => {
  it("exposes listTokens as a wrapper", () => {
    expect(typeof listTokens).toBe("function");
  });

  it("getAuthConfig GETs /api/auth/config", async () => {
    const f = mockFetchOnce({ auth_enabled: false, mode: "none", group_sharing: false });
    vi.stubGlobal("fetch", f);
    const cfg = await getAuthConfig();
    expect(f).toHaveBeenCalledWith("/api/auth/config", expect.objectContaining({ method: "GET" }));
    expect(cfg.auth_enabled).toBe(false);
  });

  it("createToken POSTs name+scope and returns the once-shown token", async () => {
    const f = mockFetchOnce({ id: "t1", token: "stoa_pat_abc", last4: "_abc", scope: "read" });
    vi.stubGlobal("fetch", f);
    const t = await createToken("cli", "read");
    // createToken now always sends expires_in_days (null = never); the backend TokenIn defaults
    // it to None, so null is equivalent to omitting it.
    expect(JSON.parse(apiCalls(f)[0][1].body))
      .toEqual({ name: "cli", scope: "read", brain_scope: null, expires_in_days: null });
    expect(t.token).toBe("stoa_pat_abc");
  });
});
