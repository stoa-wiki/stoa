import type { Meta, StoryObj } from "@storybook/react-vite";
import { ArrowRight, FileText, Network, Search } from "lucide-react";
import { TraceLine, TraceNode } from "./TraceNode";

/**
 * Patterns → TraceNode. The "how stoa found this" retrieval-transparency cue. A row of
 * nodes (search → graph walk → grounding) where a `hit` node (a source that actually
 * grounded the answer) glows verdigris. The animated edge uses the `.trace-edge` keyframe.
 * Powers the provenance UI.
 */
const meta = {
  title: "Patterns/TraceNode",
  component: TraceNode,
  tags: ["autodocs"],
  argTypes: { hit: { control: "boolean" } },
  args: { hit: false, children: "vector search" },
} satisfies Meta<typeof TraceNode>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Single: Story = {};
export const Hit: Story = { args: { hit: true, children: "grounded in 3 sources" } };

export const RetrievalPath: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <TraceLine>
      <TraceNode>
        <Search className="size-3" /> vector + lexical
      </TraceNode>
      <ArrowRight className="size-3.5 text-muted-foreground" aria-hidden />
      <TraceNode>
        <Network className="size-3" /> graph walk
      </TraceNode>
      <ArrowRight className="size-3.5 text-muted-foreground" aria-hidden />
      <TraceNode hit>
        <FileText className="size-3" /> 3 sources grounded
      </TraceNode>
    </TraceLine>
  ),
};
