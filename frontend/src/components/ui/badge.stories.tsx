import type { Meta, StoryObj } from "@storybook/react-vite";
import { AlertTriangle, Check, Info, Sparkles } from "lucide-react";
import { Badge } from "./badge";

/**
 * UI → Badge. Compact status/label pills. `default` (terracotta), `secondary` (neutral),
 * `destructive`, `outline`, `ghost`, plus the SOFT-TINT status chips — `success` / `warn` /
 * `info` / `softAccent` (the design's `.chip-ok`/`.chip-warn`/`.chip-accent`: a translucent
 * tint fill + the saturated color as text). For the honest hosting badge + entity-type dots
 * see the Patterns section (they compose Badge/spans with the loc + chart tokens).
 */
const meta = {
  title: "UI/Badge",
  component: Badge,
  tags: ["autodocs"],
  argTypes: {
    variant: {
      control: "select",
      options: [
        "default", "secondary", "destructive", "outline", "ghost",
        "success", "warn", "info", "softAccent",
      ],
    },
  },
  args: { children: "Badge", variant: "default" },
} satisfies Meta<typeof Badge>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {};
export const Secondary: Story = { args: { variant: "secondary", children: "Private" } };
export const Destructive: Story = { args: { variant: "destructive", children: "Error" } };
export const Outline: Story = { args: { variant: "outline", children: "Draft" } };

export const AllVariants: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
      {(["default", "secondary", "destructive", "outline", "ghost"] as const).map((v) => (
        <Badge key={v} variant={v}>
          {v}
        </Badge>
      ))}
      <Badge variant="secondary">
        <Check /> Saved
      </Badge>
    </div>
  ),
};

/** The soft-tint status chips — a calm translucent fill (ported from the design's chips). */
export const StatusChips: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
      <Badge variant="success"><Check /> Saved</Badge>
      <Badge variant="warn"><AlertTriangle /> Needs review</Badge>
      <Badge variant="info"><Info /> Indexing</Badge>
      <Badge variant="softAccent"><Sparkles /> New</Badge>
    </div>
  ),
};
