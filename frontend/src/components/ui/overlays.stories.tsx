import type { Meta, StoryObj } from "@storybook/react-vite";
import { Home, Plug, Settings } from "lucide-react";
import { Button } from "./button";
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "./command";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "./dialog";
import { Popover, PopoverContent, PopoverTrigger } from "./popover";
import { ScrollArea } from "./scroll-area";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "./sheet";

/**
 * UI → Overlays. Dialog, Sheet (the settings drawer + Activity panel), Popover, Command
 * (the ⌘K palette base), ScrollArea. All use the elevated/popover surface tokens.
 */
const meta: Meta = {
  title: "UI/Overlays",
  tags: ["autodocs"],
  parameters: { layout: "centered" },
};
export default meta;
type Story = StoryObj;

export const DialogStory: Story = {
  name: "Dialog",
  render: () => (
    <Dialog>
      <DialogTrigger asChild>
        <Button>Delete brain…</Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete this brain?</DialogTitle>
          <DialogDescription>
            This removes the derived graph and pages. Your original sources stay on disk.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline">Cancel</Button>
          <Button variant="destructive">Delete</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  ),
};

export const SheetStory: Story = {
  name: "Sheet (drawer)",
  render: () => (
    <Sheet>
      <SheetTrigger asChild>
        <Button variant="outline">
          <Settings /> Settings
        </Button>
      </SheetTrigger>
      <SheetContent>
        <SheetHeader>
          <SheetTitle>Settings</SheetTitle>
          <SheetDescription>Models, providers, and sharing for this brain.</SheetDescription>
        </SheetHeader>
      </SheetContent>
    </Sheet>
  ),
};

export const PopoverStory: Story = {
  name: "Popover",
  render: () => (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline">Open popover</Button>
      </PopoverTrigger>
      <PopoverContent className="text-sm">
        A lightweight floating surface for context pills, menus, and quick pickers.
      </PopoverContent>
    </Popover>
  ),
};

export const CommandPalette: Story = {
  name: "Command (⌘K base)",
  render: () => (
    <Command className="w-[420px] rounded-lg border shadow-md">
      <CommandInput placeholder="Search actions, brains, concepts…" />
      <CommandList>
        <CommandEmpty>No results found.</CommandEmpty>
        <CommandGroup heading="Navigate">
          <CommandItem>
            <Home /> Go home
          </CommandItem>
          <CommandItem>
            <Plug /> Connect a tool
          </CommandItem>
          <CommandItem>
            <Settings /> Settings
          </CommandItem>
        </CommandGroup>
      </CommandList>
    </Command>
  ),
};

export const ScrollAreaStory: Story = {
  name: "ScrollArea",
  render: () => (
    <ScrollArea className="h-40 w-64 rounded-md border p-3 text-sm">
      <div className="flex flex-col gap-2">
        {Array.from({ length: 20 }, (_, i) => (
          <div key={i}>Source document {i + 1}</div>
        ))}
      </div>
    </ScrollArea>
  ),
};
