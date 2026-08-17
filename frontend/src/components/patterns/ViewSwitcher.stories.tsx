import type { Meta, StoryObj } from "@storybook/react-vite";
import { useState } from "react";
import { ViewSwitcher } from "./ViewSwitcher";

/**
 * Patterns → ViewSwitcher. The Library/Wiki segmented control with a spring-animated active
 * pill. Ported from the design's `.viewseg`. Default view is Overview.
 */
const meta: Meta<typeof ViewSwitcher> = {
  title: "Patterns/ViewSwitcher",
  component: ViewSwitcher,
  tags: ["autodocs"],
};
export default meta;
type Story = StoryObj<typeof ViewSwitcher>;

const OPTIONS = [
  { value: "overview", label: "Overview" },
  { value: "pages", label: "Pages" },
  { value: "concepts", label: "Concepts" },
  { value: "graph", label: "Graph" },
];

export const LibraryViews: Story = {
  render: function Render() {
    const [value, setValue] = useState("overview");
    return <ViewSwitcher options={OPTIONS} value={value} onChange={setValue} />;
  },
};
