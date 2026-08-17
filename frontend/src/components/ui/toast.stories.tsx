import type { Meta, StoryObj } from "@storybook/react-vite";
import { Button } from "./button";
import { Toaster, toast } from "./toast";

/**
 * UI → Toast. The transient bottom-right notification stack (ported from the design's
 * store-driven `Toasts`). Fire one from anywhere with `toast(text, tone)` — tones: ok
 * (default) / info / warn / danger. Mount `<Toaster />` once near the app root (stoa mounts
 * it in AppShell). Each toast auto-dismisses (~3.4s) or dismisses on click; springy enter/exit.
 */
const meta: Meta = {
  title: "UI/Toast",
  tags: ["autodocs"],
  parameters: { layout: "centered" },
};
export default meta;
type Story = StoryObj;

export const Tones: Story = {
  render: () => (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
      <Button onClick={() => toast("Saved to your brain")}>Saved (ok)</Button>
      <Button variant="secondary" onClick={() => toast("Indexing 3 sources…", "info")}>
        Info
      </Button>
      <Button variant="secondary" onClick={() => toast("2 files still need review", "warn")}>
        Warn
      </Button>
      <Button variant="destructive" onClick={() => toast("Ingest failed — retry when ready", "danger")}>
        Danger
      </Button>
      {/* The live stack renders here (normally mounted once at the app root). */}
      <Toaster />
    </div>
  ),
};
