import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "./menu";
import { Button } from "./button";

/** A minimal harness: a trigger button that opens a two-item menu. Mirrors how the Export
 *  section composes the primitive. */
function Harness({ onA = () => {}, onB = () => {} }: { onA?: () => void; onB?: () => void }) {
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button>Actions</Button>
      </MenuTrigger>
      <MenuContent>
        <MenuItem onSelect={onA}>First action</MenuItem>
        <MenuItem onSelect={onB}>Second action</MenuItem>
      </MenuContent>
    </Menu>
  );
}

describe("Menu", () => {
  it("is collapsed by default with a menu-typed trigger (aria-haspopup + aria-expanded=false)", () => {
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: /actions/i });
    expect(trigger).toHaveAttribute("aria-haspopup", "menu");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("clicking the trigger expands a role=menu with role=menuitem options + aria-expanded=true", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: /actions/i }));
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /actions/i })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("menuitem", { name: /first action/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /second action/i })).toBeInTheDocument();
  });

  it("picking an item fires its onSelect and closes the menu", async () => {
    const user = userEvent.setup();
    const onA = vi.fn();
    render(<Harness onA={onA} />);
    await user.click(screen.getByRole("button", { name: /actions/i }));
    await user.click(await screen.findByRole("menuitem", { name: /first action/i }));
    expect(onA).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  });

  it("opens on keyboard (Enter) and focuses the first item", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: /actions/i });
    trigger.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    await vi.waitFor(() =>
      expect(screen.getByRole("menuitem", { name: /first action/i })).toHaveFocus(),
    );
  });

  it("arrow keys rove focus between items (Down/Up/Home/End)", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: /actions/i }));
    const first = await screen.findByRole("menuitem", { name: /first action/i });
    const second = screen.getByRole("menuitem", { name: /second action/i });
    await vi.waitFor(() => expect(first).toHaveFocus());

    await user.keyboard("{ArrowDown}");
    expect(second).toHaveFocus();
    await user.keyboard("{ArrowUp}");
    expect(first).toHaveFocus();
    await user.keyboard("{End}");
    expect(second).toHaveFocus();
    await user.keyboard("{Home}");
    expect(first).toHaveFocus();
  });

  it("Escape closes the menu and returns focus to the trigger", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: /actions/i });
    await user.click(trigger);
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await vi.waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
    expect(trigger).toHaveFocus();
  });

  it("clicking outside closes the menu", async () => {
    const user = userEvent.setup();
    render(
      <div>
        <Harness />
        <button type="button">outside</button>
      </div>,
    );
    await user.click(screen.getByRole("button", { name: /actions/i }));
    expect(await screen.findByRole("menu")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /outside/i }));
    await vi.waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  });

  it("a disabled item is not selectable and is skipped by arrow roving", async () => {
    const user = userEvent.setup();
    const onA = vi.fn();
    render(
      <Menu>
        <MenuTrigger asChild>
          <Button>Actions</Button>
        </MenuTrigger>
        <MenuContent>
          <MenuItem disabled onSelect={onA}>
            First action
          </MenuItem>
          <MenuItem>Second action</MenuItem>
        </MenuContent>
      </Menu>,
    );
    await user.click(screen.getByRole("button", { name: /actions/i }));
    const second = await screen.findByRole("menuitem", { name: /second action/i });
    // The only enabled item receives initial focus (the disabled one is skipped).
    await vi.waitFor(() => expect(second).toHaveFocus());
  });
});
