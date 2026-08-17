import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useHostingEdition } from "./useHostingEdition";
import * as instanceApi from "../api/instance";

function wrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
}

beforeEach(() => vi.restoreAllMocks());

describe("useHostingEdition (explicit flag, never auto-detected)", () => {
  it("returns the instance's explicit edition once loaded", async () => {
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "managed" });
    const { result } = renderHook(() => useHostingEdition(), { wrapper: wrapper() });
    await waitFor(() => expect(result.current).toBe("managed"));
  });

  it("reflects a local edition verbatim (no inference from anything else)", async () => {
    vi.spyOn(instanceApi, "getInstanceConfig").mockResolvedValue({ hosting_edition: "local" });
    const { result } = renderHook(() => useHostingEdition(), { wrapper: wrapper() });
    await waitFor(() => expect(result.current).toBe("local"));
  });

  it("falls back to self-hosted on error — never crashes, never over-claims managed", async () => {
    vi.spyOn(instanceApi, "getInstanceConfig").mockRejectedValue(new Error("boom"));
    const { result } = renderHook(() => useHostingEdition(), { wrapper: wrapper() });
    // Fail-safe default is immediate and stays put.
    expect(result.current).toBe("self-hosted");
    await waitFor(() => expect(result.current).toBe("self-hosted"));
  });
});
