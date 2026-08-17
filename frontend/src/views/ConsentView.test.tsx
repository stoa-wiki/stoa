import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ConsentView } from "./ConsentView";
import * as client from "@/api/client";

// window.location.assign is a native, non-configurable function in jsdom — replace the whole
// location object (as the client tests do) with a spy-able assign, and restore it afterwards so
// the stub can't leak into sibling tests.
let assign: ReturnType<typeof vi.fn>;
let origLocation: Location;
beforeEach(() => {
  vi.restoreAllMocks();
  assign = vi.fn();
  origLocation = window.location;
  Object.defineProperty(window, "location", {
    configurable: true,
    value: { ...origLocation, assign },
  });
});
afterEach(() => {
  Object.defineProperty(window, "location", { configurable: true, value: origLocation });
});

const details = (over: Partial<client.ConsentDetails> = {}): client.ConsentDetails => ({
  client_name: "ChatGPT",
  scope: "read",
  scope_human: "Read your brains and ask questions",
  redirect_host: "chatgpt.com",
  loopback: false,
  ...over,
});

function renderConsent(rid = "rid-123") {
  return render(
    <MemoryRouter initialEntries={[`/oauth/consent/${rid}`]}>
      <Routes>
        <Route path="/oauth/consent/:rid" element={<ConsentView />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("ConsentView", () => {
  it("renders client name, redirect host, human scope, and Allow/Deny buttons", async () => {
    vi.spyOn(client, "getConsent").mockResolvedValue(details());
    renderConsent();
    expect(await screen.findByText("ChatGPT")).toBeInTheDocument();
    expect(screen.getByText(/chatgpt\.com/)).toBeInTheDocument();
    expect(screen.getByText(/Read your brains and ask questions/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /allow/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /deny/i })).toBeInTheDocument();
  });

  it("clicking Allow POSTs approve=true and navigates to redirect_to", async () => {
    vi.spyOn(client, "getConsent").mockResolvedValue(details());
    const decide = vi.spyOn(client, "decideConsent").mockResolvedValue({
      redirect_to: "https://chatgpt.com/aip/cb?code=xyz&state=abc",
    });
    renderConsent("rid-123");
    await screen.findByText("ChatGPT");

    await userEvent.click(screen.getByRole("button", { name: /allow/i }));
    await waitFor(() => expect(decide).toHaveBeenCalledWith("rid-123", true));
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith("https://chatgpt.com/aip/cb?code=xyz&state=abc"));
  });

  it("clicking Deny POSTs approve=false and navigates to the returned url", async () => {
    vi.spyOn(client, "getConsent").mockResolvedValue(details());
    const decide = vi.spyOn(client, "decideConsent").mockResolvedValue({
      redirect_to: "https://chatgpt.com/aip/cb?error=access_denied&state=abc",
    });
    renderConsent("rid-9");
    await screen.findByText("ChatGPT");

    await userEvent.click(screen.getByRole("button", { name: /deny/i }));
    await waitFor(() => expect(decide).toHaveBeenCalledWith("rid-9", false));
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith("https://chatgpt.com/aip/cb?error=access_denied&state=abc"));
  });

  it("shows a loopback caution only when loopback is true", async () => {
    const getConsent = vi.spyOn(client, "getConsent");

    getConsent.mockResolvedValueOnce(details({ loopback: false }));
    const { unmount } = renderConsent();
    await screen.findByText("ChatGPT");
    expect(screen.queryByText(/runs locally on your machine/i)).not.toBeInTheDocument();
    unmount();

    getConsent.mockResolvedValueOnce(details({ loopback: true }));
    renderConsent();
    await screen.findByText("ChatGPT");
    expect(screen.getByText(/runs locally on your machine/i)).toBeInTheDocument();
  });

  it("shows a friendly error when the details fetch fails (expired request)", async () => {
    vi.spyOn(client, "getConsent").mockRejectedValue(new Error("API 404: expired"));
    renderConsent();
    expect(await screen.findByText(/expired/i)).toBeInTheDocument();
    // No decision buttons on the error screen.
    expect(screen.queryByRole("button", { name: /allow/i })).not.toBeInTheDocument();
  });

  it("shows the friendly terminal error when the decision POST fails", async () => {
    vi.spyOn(client, "getConsent").mockResolvedValue(details());
    vi.spyOn(client, "decideConsent").mockRejectedValue(new Error("API 500: boom"));
    renderConsent();
    await screen.findByText("ChatGPT");

    await userEvent.click(screen.getByRole("button", { name: /allow/i }));
    expect(await screen.findByText(/something went wrong completing authorization/i)).toBeInTheDocument();
    // Terminal — the decision buttons are gone (no in-place retry that could double-spend the code).
    expect(screen.queryByRole("button", { name: /allow/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /deny/i })).not.toBeInTheDocument();
  });

  it("disables both buttons while a decision is in flight", async () => {
    vi.spyOn(client, "getConsent").mockResolvedValue(details());
    // A never-resolving POST keeps the component in the busy state so we can observe the disabling.
    vi.spyOn(client, "decideConsent").mockReturnValue(new Promise<{ redirect_to: string }>(() => {}));
    renderConsent();
    await screen.findByText("ChatGPT");

    const allow = screen.getByRole("button", { name: /allow/i });
    const deny = screen.getByRole("button", { name: /deny/i });
    await userEvent.click(allow);
    await waitFor(() => expect(allow).toBeDisabled());
    expect(deny).toBeDisabled();
  });

  it("renders a malicious client_name as inert TEXT, not live HTML (confused-deputy/XSS guard)", async () => {
    const evil = '<img src=x onerror="alert(1)">';
    vi.spyOn(client, "getConsent").mockResolvedValue(details({ client_name: evil }));
    const { container } = renderConsent();
    // The exact string appears verbatim as text...
    expect(await screen.findByText(evil)).toBeInTheDocument();
    // ...and NOT as a live <img> element injected into the DOM.
    expect(container.querySelector("img")).toBeNull();
  });
});
