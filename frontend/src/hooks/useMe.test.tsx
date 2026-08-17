import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useMe } from "./useMe";
import * as authApi from "../api/auth";

function wrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
}

beforeEach(() => vi.restoreAllMocks());

describe("useMe (instance owner-ness)", () => {
  it("surfaces the resolved identity once loaded", async () => {
    vi.spyOn(authApi, "getMe").mockResolvedValue({ email: "op@x.io", is_owner: true, source: "oidc" });
    const { result } = renderHook(() => useMe(), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.isOwner).toBe(true));
    expect(result.current.email).toBe("op@x.io");
    expect(result.current.source).toBe("oidc");
  });

  it("maps a non-owner caller to isOwner=false", async () => {
    vi.spyOn(authApi, "getMe").mockResolvedValue({ email: "m@x.io", is_owner: false, source: "oidc" });
    const { result } = renderHook(() => useMe(), { wrapper: wrapper() });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.isOwner).toBe(false);
  });

  it("defaults to a NON-owner while loading and on error — never flashes owner-only UI", async () => {
    vi.spyOn(authApi, "getMe").mockRejectedValue(new Error("401"));
    const { result } = renderHook(() => useMe(), { wrapper: wrapper() });
    // Fail-safe default is immediate (hidden owner surfaces) and holds after the error resolves.
    expect(result.current.isOwner).toBe(false);
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.isOwner).toBe(false);
  });
});
