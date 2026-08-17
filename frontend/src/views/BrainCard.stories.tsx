import type { Meta, StoryObj } from "@storybook/react-vite";
import { motion } from "motion/react";
import { BrainCard } from "./BrainCard";
import { listContainer } from "@/lib/motion";

/**
 * Views → Home → BrainCard. The dashboard recognition card, shown OWNED vs SHARED-with-me.
 * An OWNED brain is the calm default (no accent). A SHARED brain wears a subtle verdigris left
 * edge-accent PLUS a "Shared by {name}" line with a Users icon — distinguishable by text + icon,
 * never hue alone (colorblind-safe). This is the SAME component Home renders, so what you review here
 * can't drift from production. Flip the Storybook theme toggle to check both Paper (light) + dark.
 *
 * BrainCard is a `motion.button` carrying the `listItem` stagger variant, so each story wraps it in a
 * `listContainer` (`initial="hidden" animate="show"`) — exactly how Home mounts it — to drive the
 * cascade and make it visible.
 */
const meta = {
  title: "Views/Home/BrainCard",
  component: BrainCard,
  parameters: { layout: "centered" },
  args: { edition: "self-hosted", onOpen: () => {} },
  decorators: [
    (Story) => (
      <motion.div
        variants={listContainer}
        initial="hidden"
        animate="show"
        style={{ display: "flex", flexDirection: "column", gap: 8, width: 520 }}
      >
        <Story />
      </motion.div>
    ),
  ],
} satisfies Meta<typeof BrainCard>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Owned: Story = {
  args: {
    brain: { id: "b1", name: "Research", description: "papers, notes, and reading list" },
  },
};

export const SharedWithMe: Story = {
  args: {
    brain: {
      id: "b2",
      name: "Team Roadmap",
      description: "specs and planning docs",
      shared: true,
      shared_by: { id: "o1", name: "Ada" },
    },
  },
};

export const OwnedVsShared: Story = {
  args: { brain: { id: "b1", name: "Research", description: "papers" } },
  parameters: { controls: { disable: true } },
  render: (args) => (
    <>
      <BrainCard
        {...args}
        brain={{ id: "b1", name: "Research", description: "papers, notes, and reading list" }}
      />
      <BrainCard
        {...args}
        brain={{
          id: "b2",
          name: "Team Roadmap",
          description: "specs and planning docs",
          shared: true,
          shared_by: { id: "o1", name: "Ada" },
        }}
      />
    </>
  ),
};
