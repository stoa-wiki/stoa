import type { Meta, StoryObj } from "@storybook/react-vite";
import { LocationBadge } from "./LocationBadge";

/**
 * Patterns → LocationBadge. The honest "where your data lives" badge. Terracotta = on your
 * machine; neutral = your own cloud (self-hosted, NOT managed); verdigris = the hosted
 * we-host edition. NEVER auto-detected — driven by an explicit instance edition flag. Keep it
 * everywhere a brain appears.
 */
const meta = {
  title: "Patterns/LocationBadge",
  component: LocationBadge,
  tags: ["autodocs"],
  argTypes: {
    location: { control: "inline-radio", options: ["local", "self-hosted", "managed"] },
    size: { control: "inline-radio", options: ["sm", "md"] },
  },
  args: { location: "local", size: "md" },
} satisfies Meta<typeof LocationBadge>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Local: Story = { args: { location: "local" } };
export const SelfHosted: Story = { args: { location: "self-hosted" } };
export const Managed: Story = { args: { location: "managed" } };

export const AllStates: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
      <LocationBadge location="local" />
      <LocationBadge location="self-hosted" />
      <LocationBadge location="managed" />
    </div>
  ),
};
