import type { Meta, StoryObj } from "@storybook/react-vite";
import { CiteMarker } from "./CiteMarker";

/**
 * Patterns → CiteMarker. The inline superscript terracotta citation chip (ported from the
 * design's `.cite-marker`). Drops inline in answer/wiki prose to point at a numbered
 * source; interactive when given `onSelect` (jumps to the source), a plain chip otherwise.
 */
const meta: Meta<typeof CiteMarker> = {
  title: "Patterns/CiteMarker",
  component: CiteMarker,
  tags: ["autodocs"],
  parameters: { layout: "padded" },
};
export default meta;
type Story = StoryObj<typeof CiteMarker>;

export const Interactive: Story = {
  args: { n: 1, onSelect: (n) => alert(`jump to source ${n}`) },
};

export const InProse: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <p className="max-w-prose text-[14.5px] leading-[1.7] text-ink-soft">
      The Q3 launch slipped two weeks after the vendor review
      <CiteMarker n={1} onSelect={() => {}} /> , and the revised date was ratified in the
      October all-hands
      <CiteMarker n={2} onSelect={() => {}} /> . Marketing confirmed the assets were ready
      regardless
      <CiteMarker n={3} onSelect={() => {}} /> .
    </p>
  ),
};

export const Row: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <div style={{ display: "flex", gap: 8 }}>
      {[1, 2, 3, 12].map((n) => (
        <CiteMarker key={n} n={n} onSelect={() => {}} />
      ))}
    </div>
  ),
};
