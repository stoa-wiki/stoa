import type { Meta, StoryObj } from "@storybook/react-vite";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { SaveDelight } from "./SaveDelight";

/**
 * Patterns → SaveDelight. The ingest "it's in your brain" celebration (CSS-only pop-in +
 * ring-out; honors reduced-motion). Fire it on a successful save. Use the replay button to
 * re-trigger it in the catalog.
 */
const meta = {
  title: "Patterns/SaveDelight",
  component: SaveDelight,
  tags: ["autodocs"],
} satisfies Meta<typeof SaveDelight>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Celebrate: Story = {
  render: function Render() {
    const [key, setKey] = useState(0);
    return (
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 16 }}>
        <SaveDelight key={key} size={72} />
        <Button variant="outline" size="sm" onClick={() => setKey((k) => k + 1)}>
          ↻ Replay
        </Button>
      </div>
    );
  },
};
