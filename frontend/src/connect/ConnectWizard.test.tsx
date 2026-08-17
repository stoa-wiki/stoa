import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { ConnectWizard, OtherClientCard } from "./ConnectWizard";
import { ConnectGallery, DevLocalNote } from "./ConnectGallery";
import { STOA_SKILL } from "./skill";

// ConnectGallery now uses useNavigate (the Back button), so it must render under a Router.
function renderRouted(ui: React.ReactNode) {
  return render(<MemoryRouter>{ui}</MemoryRouter>);
}

// Mock the token API so no network is hit (the wizard's result card reuses the shared TokenControl,
// which mints via createToken). Same pattern as ConnectDialog.test.tsx. getAuthConfig is also mocked
// because ConnectGallery now reads it via useAuthEnabled — default it to auth ON (the safe default).
const createToken = vi.fn(
  async (_name: string, scope: string) => ({ id: "t1", token: "stoa_pat_LIVE", last4: "LIVE", scope }),
);
const getAuthConfig = vi.fn(async () => ({ auth_enabled: true, mode: "oidc" }));
vi.mock("../api/auth", () => ({
  createToken: (...a: Parameters<typeof createToken>) => createToken(...a),
  getAuthConfig: () => getAuthConfig(),
}));

beforeEach(() => {
  createToken.mockReset();
  createToken.mockImplementation(async (_name: string, scope: string) =>
    ({ id: "t1", token: "stoa_pat_LIVE", last4: "LIVE", scope }));
  getAuthConfig.mockReset();
  getAuthConfig.mockResolvedValue({ auth_enabled: true, mode: "oidc" });
});

const PUBLIC = "https://demo.example.com";
const LOCAL = "http://localhost:5173";

const q1Heading = () => screen.queryByText(/which app do you want to use stoa in\?/i);

describe("ConnectWizard", () => {
  it("1. single-client, one click → result (Cursor on public origin lands directly on its config, no Q2/Q3)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={PUBLIC} />);

    await user.click(screen.getByRole("button", { name: /cursor/i }));

    // Lands directly on the result card with the real .cursor/mcp.json config… (the path also appears
    // in a caveat, so match all occurrences.)
    expect(screen.getAllByText(/\.cursor\/mcp\.json/).length).toBeGreaterThan(0);
    expect(screen.getByText(/demo\.example\.com\/mcp/)).toBeInTheDocument();
    // …and never asked Q2 ("Which Claude?") or Q3 ("How should … reach stoa?").
    expect(screen.queryByText(/which .* \?/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/how should .* reach stoa/i)).not.toBeInTheDocument();
  });

  it("2. Claude family → Q2 → result (pick Claude Code on public → its remote config)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={PUBLIC} />);

    // Clicking the single Claude family tile opens Q2 with the 2 variants (not a straight resolve).
    await user.click(screen.getByRole("button", { name: /^claude/i }));
    expect(screen.getByText(/which claude\?/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /claude code/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /claude\.ai/i })).toBeInTheDocument();
    // Claude Desktop was removed (the Desktop app can't add an MCP server or skill), so it's absent.
    expect(screen.queryByRole("button", { name: /claude desktop/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /claude code/i }));

    // Public stoa + Claude Code → exactly one viable path (remote) → straight to the result card.
    // (Result header is the prototype's "Connect <name>" serif title + a "Ready" chip.)
    expect(screen.getByText(/connect claude code/i)).toBeInTheDocument();
    expect(screen.getByText(/\.mcp\.json/)).toBeInTheDocument();
    expect(screen.queryByText(/where is your brain running/i)).not.toBeInTheDocument();
  });

  it("3. choose-path Q3 (Claude Code on LOCAL origin offers stdio (recommended) + remote; picking stdio → `stoa mcp`, no token)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={LOCAL} />);

    await user.click(screen.getByRole("button", { name: /^claude/i }));
    await user.click(screen.getByRole("button", { name: /claude code/i }));

    // Two viable paths on a local stoa → Q3 (the prototype's "Where is your brain running?" transport
    // step: two tone-coded cards — "On this machine" (local, recommended) + "On a server…" (remote)).
    expect(screen.getByText(/where is your brain running/i)).toBeInTheDocument();
    const stdioChoice = screen.getByRole("button", { name: /on this machine/i });
    expect(stdioChoice).toBeInTheDocument();
    expect(within(stdioChoice).getByText(/recommended/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /on a server, over the internet/i })).toBeInTheDocument();

    await user.click(stdioChoice);

    // The local-stdio result: the tokenless `stoa mcp` machine-trust setup — NO token control.
    expect(screen.getAllByText(/stoa mcp/i).length).toBeGreaterThan(0);
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /generate token/i })).not.toBeInTheDocument();
  });

  it("3b. FIX 3: a local-stdio result is COPY-AND-GO — renders the real config JSON ({ command, args }) with a Copy button, not just a bare command + docs link", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={LOCAL} />);

    await user.click(screen.getByRole("button", { name: /^claude/i }));
    await user.click(screen.getByRole("button", { name: /claude code/i }));
    await user.click(screen.getByRole("button", { name: /on this machine/i }));

    // The config snippet is present as a copyable Block: it carries the actual stdio command/args,
    // borrowing Claude Code's own `mcpServers` config shape — copy-and-go, not a bare `stoa mcp` line.
    const label = screen.getByText(/\.mcp\.json/);
    const block = label.closest("div")!.parentElement!; // Block: label row + <pre>
    expect(within(block).getByText(/"command"/)).toBeInTheDocument();
    const pre = block.querySelector("pre")!;
    expect(pre.textContent).toContain('"command": "stoa"');
    expect(pre.textContent).toContain("mcp");
    expect(pre.textContent).toContain("mcpServers");
    // Still tokenless machine trust: no token/url leaks into the stdio snippet, no token control.
    expect(pre.textContent).not.toContain("Bearer");
    expect(pre.textContent).not.toContain("/mcp\"");
    expect(within(block).getByRole("button", { name: /copy/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /generate token/i })).not.toBeInTheDocument();
  });

  it("4. incompatible fork (ChatGPT on LOCAL origin → reason + two remedies, NO dead localhost URL, pick-local returns to Q1)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={LOCAL} />);

    await user.click(screen.getByRole("button", { name: /chatgpt/i }));

    // The fork card: the reason mentions a public URL, and BOTH remedies are offered. ("public URL"
    // appears in both the reason and the deploy button, so match all.)
    expect(screen.getAllByText(/public url/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/running locally right now/i)).toBeInTheDocument();
    const deploy = screen.getByRole("link", { name: /deploy stoa to a public url/i });
    expect(deploy).toBeInTheDocument();
    expect(deploy).toHaveAttribute("href");
    const pickLocal = screen.getByRole("button", { name: /pick an app that runs on your machine/i });
    expect(pickLocal).toBeInTheDocument();

    // LOAD-BEARING: no dead localhost /mcp URL is presented as a working endpoint anywhere on the fork.
    expect(screen.queryByText(/localhost:5173\/mcp/)).not.toBeInTheDocument();
    expect(screen.queryByText(/localhost.*\/mcp/i)).not.toBeInTheDocument();

    // "Pick an app that runs on your machine" returns to Q1 (filter-to-local is the product-first reset).
    await user.click(pickLocal);
    expect(q1Heading()).toBeInTheDocument();
  });

  it("4b. FIX 4: 'pick an app that runs on your machine' filters Q1 to LOCAL-capable apps (excludes ChatGPT/Claude/Amazon Quick, includes Claude Code/Cursor/openclaw)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={LOCAL} />);

    await user.click(screen.getByRole("button", { name: /chatgpt/i }));
    await user.click(screen.getByRole("button", { name: /pick an app that runs on your machine/i }));

    // Back on Q1, but filtered: the local hint shows and the cloud-only apps are gone.
    expect(q1Heading()).toBeInTheDocument();
    expect(screen.getByText(/only apps that can connect to a stoa running on your machine/i)).toBeInTheDocument();
    // Cloud-only clients (no stdio + public-only remote) are EXCLUDED — no re-pick into the same wall.
    expect(screen.queryByRole("button", { name: /chatgpt/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /amazon quick/i })).not.toBeInTheDocument();
    // The Claude FAMILY tile survives (Claude Code is local-capable, even though claude.ai isn't).
    expect(screen.getByRole("button", { name: /^claude/i })).toBeInTheDocument();
    // Local-capable apps remain pickable.
    expect(screen.getByRole("button", { name: /cursor/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /openclaw/i })).toBeInTheDocument();
  });

  it("4c. FIX 5: the Claude family tile carries a surface hint ('Web · Code')", () => {
    render(<ConnectWizard origin={PUBLIC} />);
    // The family tile signals it contains multiple surfaces (Web/Code), not a bare "Claude".
    // (Desktop was removed — the Desktop app can't add an MCP server or skill.)
    expect(screen.getByText(/web · code/i)).toBeInTheDocument();
  });

  it("5. result token control only when needed (Cursor remote shows read/write control; Claude.ai OAuth shows NONE)", async () => {
    const user = userEvent.setup();

    // A remote PAT client (Cursor, public) → the read/write token control IS shown.
    const { unmount } = render(<ConnectWizard origin={PUBLIC} />);
    await user.click(screen.getByRole("button", { name: /cursor/i }));
    expect(screen.getByRole("radio", { name: /read/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /generate token/i })).toBeInTheDocument();
    unmount();

    // An OAuth-only client (Claude.ai on public) → guided consent, NO token control.
    render(<ConnectWizard origin={PUBLIC} />);
    await user.click(screen.getByRole("button", { name: /^claude/i }));
    await user.click(screen.getByRole("button", { name: /claude\.ai/i }));
    // The result card renders the guided ui-steps (browser sign-in) …
    expect(screen.getByText(/add custom connector/i)).toBeInTheDocument();
    // … and NO token control at all (OAuth mints nothing).
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /generate token/i })).not.toBeInTheDocument();
    expect(createToken).not.toHaveBeenCalled();
  });

  it("5b. LOAD-BEARING: Amazon Quick on a public stoa (auth ON) DOES show the token control — its Remote-MCP dialog is header/PAT, not OAuth consent — while ChatGPT (OAuth-only) shows NONE", async () => {
    const user = userEvent.setup();

    // Amazon Quick: header/PAT Remote-MCP dialog → its ui-steps consume a pasted token, so the wizard
    // MUST offer the inline mint control (scope radios + Generate) so the user mints the PAT the steps
    // then tell them to paste into Quick's Headers field. (auth ON is the default + Quick is public-only,
    // so this is the only origin it ever resolves to a result card on — where minting works.)
    const { unmount } = render(<ConnectWizard origin={PUBLIC} />);
    await user.click(screen.getByRole("button", { name: /amazon quick/i }));

    // The result card renders its header/PAT ui-steps — a step names the Authorization: Bearer header
    // the user pastes the minted PAT into (the phrase appears in the step + the caveat, so match all).
    expect(screen.getAllByText(/bearer <your-stoa-pat>/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/authorization/i).length).toBeGreaterThan(0);
    // … AND the token control IS shown (scope radios + Generate) so the user can mint the PAT inline.
    expect(screen.getByRole("radio", { name: /read/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /generate token/i })).toBeInTheDocument();
    // The minted token is surfaced in the dedicated copy row (so it can be pasted into Headers).
    await user.click(screen.getByRole("radio", { name: /read/i }));
    await user.click(screen.getByRole("button", { name: /generate token/i }));
    expect(await screen.findByTestId("minted-token-row")).toBeInTheDocument();
    expect(createToken).toHaveBeenCalledTimes(1);
    unmount();

    // ChatGPT (OAuth-only, public origin) → guided browser consent, NO token control, nothing minted.
    createToken.mockClear();
    render(<ConnectWizard origin={PUBLIC} />);
    await user.click(screen.getByRole("button", { name: /chatgpt/i }));
    expect(screen.getAllByText(/developer mode/i).length).toBeGreaterThan(0);
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /generate token/i })).not.toBeInTheDocument();
    expect(createToken).not.toHaveBeenCalled();
  });

  it("5c. FIX 2: the Cursor result card shows the in-context caveat but HIDES the docOnly 'illustrative link' one", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={PUBLIC} />);

    await user.click(screen.getByRole("button", { name: /cursor/i }));

    // The genuinely-in-context caveat (type-field reconciliation) still shows …
    expect(screen.getByText(/both are valid ways to reach the same endpoint/i)).toBeInTheDocument();
    // … but the docOnly caveat authored for the STATIC docs ("use the in-app /connect gallery"
    // button) is filtered out — the user IS in the gallery, and the button already carries their host.
    expect(screen.queryByText(/illustrative/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/in-app \/connect gallery/i)).not.toBeInTheDocument();
  });

  // FIX 2 (no-auth / none mode): the wizard's remote ResultCard mints a PAT for PAT clients, but a
  // none-mode stoa 400s the mint. With authEnabled={false} it must HIDE minting, explain it, and
  // render a tokenless config. A local stoa is the exact none-mode case, so use Cursor on LOCAL.
  it("F2a. remote PAT path with authEnabled={false}: no token control, no-auth note, tokenless config, nothing minted", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={LOCAL} authEnabled={false} />);

    await user.click(screen.getByRole("button", { name: /cursor/i }));

    // No token control at all (the dead Generate button is gone).
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /generate token/i })).not.toBeInTheDocument();
    // The no-auth note explains WHY there's no token step.
    expect(screen.getByText(/without authentication/i)).toBeInTheDocument();
    // The config is tokenless: real endpoint, no Bearer/placeholder.
    expect(screen.getByText(/localhost:5173\/mcp/)).toBeInTheDocument();
    expect(screen.queryByText(/Bearer/)).not.toBeInTheDocument();
    expect(screen.queryByText(/<YOUR-STOA-PAT>/)).not.toBeInTheDocument();
    // Nothing minted.
    expect(createToken).not.toHaveBeenCalled();
  });

  it("F2b. authEnabled defaults to true — the wizard still shows the token control for a remote PAT client", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={PUBLIC} />);   // no authEnabled prop → defaults true
    await user.click(screen.getByRole("button", { name: /cursor/i }));
    expect(screen.getByRole("button", { name: /generate token/i })).toBeInTheDocument();
    expect(screen.getByText(/<YOUR-STOA-PAT>/)).toBeInTheDocument();
    expect(screen.queryByText(/without authentication/i)).not.toBeInTheDocument();
  });

  it("F2c. local-stdio path is unaffected by authEnabled={false} — it was already tokenless machine-trust", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={LOCAL} authEnabled={false} />);
    await user.click(screen.getByRole("button", { name: /^claude/i }));
    await user.click(screen.getByRole("button", { name: /claude code/i }));
    await user.click(screen.getByRole("button", { name: /on this machine/i }));
    // Still the tokenless stdio setup; no token control (same as before), no crash from the new flag.
    expect(screen.getAllByText(/stoa mcp/i).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: /generate token/i })).not.toBeInTheDocument();
  });

  it("Q1 offers an 'Other / any MCP client' fallback that expands to the generic endpoint + config (never a dead end)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={PUBLIC} />);

    // The fallback card is present on Q1 (collapsed by default — no config shown yet).
    const other = screen.getByRole("button", { name: /other \/ any mcp client/i });
    expect(other).toBeInTheDocument();
    expect(screen.queryByText(/demo\.example\.com\/mcp/)).not.toBeInTheDocument();

    // Expanding reveals the real endpoint + a canonical MCP config shape (with a Bearer PAT placeholder).
    await user.click(other);
    expect(screen.getAllByText(/demo\.example\.com\/mcp/).length).toBeGreaterThan(0);
    expect(screen.getByText(/"mcpServers"/)).toBeInTheDocument();
    expect(screen.getByText(/Bearer <YOUR-STOA-PAT>/)).toBeInTheDocument();
    // The read-only-by-default promise rides along on the fallback too.
    expect(screen.getByText(/read-only by default/i)).toBeInTheDocument();
  });

  it("OtherClientCard uses the given origin verbatim in the endpoint", async () => {
    const user = userEvent.setup();
    render(<OtherClientCard origin={LOCAL} />);
    await user.click(screen.getByRole("button", { name: /other \/ any mcp client/i }));
    // The generic endpoint = origin + /mcp — a localhost origin renders the localhost endpoint.
    expect(screen.getAllByText(/localhost:5173\/mcp/).length).toBeGreaterThan(0);
  });

  it("6. start over resets to Q1", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={PUBLIC} />);

    await user.click(screen.getByRole("button", { name: /cursor/i }));
    expect(q1Heading()).not.toBeInTheDocument();       // on the result card now

    await user.click(screen.getByRole("button", { name: /start over/i }));
    expect(q1Heading()).toBeInTheDocument();            // back at Q1
  });
});

describe("SkillCallout placements", () => {
  it("A. the /connect page shows the skill BANNER callout (KEEP our agentskills.io mention)", () => {
    renderRouted(<ConnectGallery />);
    // The banner's standard-format framing line is present on the page (it sits below the
    // mode switcher — but it stays).
    const framing = screen.getByText(/import it into any skills-capable client/i);
    expect(framing).toBeInTheDocument();
    // The banner framing (skill name/summary) is present, distinguishing it from the footer wording.
    expect(screen.getByText(STOA_SKILL.name)).toBeInTheDocument();
    // The banner is NOT the footer variant — no "pairs with the connector" line on the bare page.
    expect(screen.queryByText(/pairs with the connector/i)).not.toBeInTheDocument();
  });

  it("B. the wizard RESULT card shows the footer callout (Cursor remote → footer present after connect steps)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={PUBLIC} />);
    await user.click(screen.getByRole("button", { name: /cursor/i }));

    // On the result card: the footer callout's "pairs with the connector" reminder is present, and it
    // exposes the real SKILL.md controls (View / Copy / Download).
    expect(screen.getByText(/pairs with the connector/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /download skill\.md/i })).toBeInTheDocument();
    expect(screen.getByText(/import it into any skills-capable client/i)).toBeInTheDocument();
  });

  it("B2. the local-stdio result card also shows the footer callout (Claude Code stdio on local)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={LOCAL} />);
    await user.click(screen.getByRole("button", { name: /^claude/i }));
    await user.click(screen.getByRole("button", { name: /claude code/i }));
    await user.click(screen.getByRole("button", { name: /on this machine/i }));

    expect(screen.getByText(/pairs with the connector/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /download skill\.md/i })).toBeInTheDocument();
  });

  it("C. the INCOMPATIBLE fork card does NOT show the skill callout (no connection to pair with)", async () => {
    const user = userEvent.setup();
    render(<ConnectWizard origin={LOCAL} />);
    await user.click(screen.getByRole("button", { name: /chatgpt/i }));

    // The fork card is showing (remedies present) …
    expect(screen.getByRole("button", { name: /pick an app that runs on your machine/i })).toBeInTheDocument();
    // … but NO skill callout — there's no established connection to pair a skill with here.
    expect(screen.queryByText(/pairs with the connector/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /download skill\.md/i })).not.toBeInTheDocument();
  });
});

describe("DevLocalNote (split-dev expectation-setter, fix/vite-mcp-proxy)", () => {
  it("shows the dev-forwarding note on a LOCALHOST origin, with the injected :5173/mcp URL", () => {
    render(<DevLocalNote origin={LOCAL} />);
    // The one-line note is present and names the exact injected connect URL (origin + /mcp).
    expect(screen.getByText(/forwards to your stoa backend/i)).toBeInTheDocument();
    expect(screen.getByText("http://localhost:5173/mcp")).toBeInTheDocument();
  });

  it("does NOT show the note on a PUBLIC origin (production single-origin needs no note)", () => {
    const { container } = render(<DevLocalNote origin={PUBLIC} />);
    expect(screen.queryByText(/forwards to your stoa backend/i)).not.toBeInTheDocument();
    // Renders nothing at all on a public origin.
    expect(container).toBeEmptyDOMElement();
  });
});

describe("ConnectGallery (two-tab page)", () => {
  it("7. renders a Guided tab (default → wizard Q1) and an All clients tab (the card grid); switching works", async () => {
    const user = userEvent.setup();
    renderRouted(<ConnectGallery />);

    // Guided is the default tab → the wizard's Q1 shows; the classic grid's group heading does not.
    expect(screen.getByRole("tab", { name: /guided/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /all clients/i })).toBeInTheDocument();
    expect(screen.getByText(/which app do you want to use stoa in\?/i)).toBeInTheDocument();
    expect(screen.queryByText(/^command line$/i)).not.toBeInTheDocument();

    // Switch to All clients → the classic card grid renders (its "Command line" group is unique to it),
    // and the wizard's Q1 heading is gone.
    await user.click(screen.getByRole("tab", { name: /all clients/i }));
    expect(await screen.findByText(/^command line$/i)).toBeInTheDocument();
    expect(screen.queryByText(/which app do you want to use stoa in\?/i)).not.toBeInTheDocument();
  });

  it("the All-clients grid ALSO carries the 'Other' fallback (never a dead end in either tab)", async () => {
    const user = userEvent.setup();
    renderRouted(<ConnectGallery />);
    await user.click(screen.getByRole("tab", { name: /all clients/i }));
    // The same generic-MCP fallback card is present in the browse grid, not just the guided wizard.
    expect(await screen.findByRole("button", { name: /other \/ any mcp client/i })).toBeInTheDocument();
  });

  it("the guided page's skill banner is the prototype's 'stoa ships a Skill' verdigris callout", () => {
    renderRouted(<ConnectGallery />);
    // The banner leads with the prototype's "stoa ships a Skill" line (its warm verdigris card) while
    // KEEPING our agentskills.io framing + the skill name.
    expect(screen.getByText(/stoa ships a skill/i)).toBeInTheDocument();
    expect(screen.getByText(STOA_SKILL.name)).toBeInTheDocument();
    expect(screen.getByText(/import it into any skills-capable client/i)).toBeInTheDocument();
  });
});
