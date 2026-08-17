import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { useAuthEnabled } from "./useAuthEnabled";

// Mock the auth-config API so no network is hit.
const getAuthConfig = vi.fn(async () => ({ auth_enabled: true, mode: "oidc" }));
vi.mock("../api/auth", () => ({ getAuthConfig: () => getAuthConfig() }));

beforeEach(() => {
  getAuthConfig.mockReset();
  getAuthConfig.mockResolvedValue({ auth_enabled: true, mode: "oidc" });
});

// A tiny probe component that renders the hook's value as text.
function Probe() {
  const authEnabled = useAuthEnabled();
  return <div data-testid="probe">{String(authEnabled)}</div>;
}
const value = () => screen.getByTestId("probe").textContent;

describe("useAuthEnabled", () => {
  it("defaults to true while loading (auth ON is the safe assumption — never hide minting on a guess)", () => {
    // A pending config → the hook must report true immediately so the token UI shows by default.
    getAuthConfig.mockReturnValue(new Promise(() => {}));   // never resolves
    render(<Probe />);
    expect(value()).toBe("true");
  });

  it("reports false once the config confirms auth is OFF (none mode)", async () => {
    getAuthConfig.mockResolvedValue({ auth_enabled: false, mode: "none" });
    render(<Probe />);
    await waitFor(() => expect(value()).toBe("false"));
  });

  it("reports true when the config confirms auth is ON", async () => {
    getAuthConfig.mockResolvedValue({ auth_enabled: true, mode: "oidc" });
    render(<Probe />);
    await waitFor(() => expect(getAuthConfig).toHaveBeenCalled());
    expect(value()).toBe("true");
  });

  it("stays true (safe default) if the config fetch errors — never hide minting on an error", async () => {
    getAuthConfig.mockRejectedValue(new Error("network"));
    render(<Probe />);
    // Give the rejected promise a tick to settle; the value must remain true (fail-safe: show minting).
    await new Promise((r) => setTimeout(r, 0));
    expect(value()).toBe("true");
  });
});
