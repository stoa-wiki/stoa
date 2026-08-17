import type { Meta, StoryObj } from "@storybook/react-vite";
import { EntityDot, EntityTypeLabel, type EntityType } from "./EntityType";

/**
 * Patterns → EntityType. The knowledge-graph type vocabulary — a colored dot per entity
 * type (org=terracotta, project=verdigris lead; person/concept/event follow). Reads from the
 * --chart-* tokens. Used by the graph nodes + Library type-delineated results.
 */
const meta: Meta<typeof EntityDot> = {
  title: "Patterns/EntityType",
  component: EntityDot,
  tags: ["autodocs"],
};
export default meta;
type Story = StoryObj<typeof EntityDot>;

const TYPES: EntityType[] = ["organization", "project", "person", "concept", "event"];

export const Dots: Story = {
  render: () => (
    <div style={{ display: "flex", gap: 18, alignItems: "center" }}>
      {TYPES.map((t) => (
        <EntityDot key={t} type={t} className="size-4" />
      ))}
    </div>
  ),
};

export const Labels: Story = {
  render: () => (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {TYPES.map((t) => (
        <EntityTypeLabel key={t} type={t} />
      ))}
    </div>
  ),
};
