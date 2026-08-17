import type { Meta, StoryObj } from "@storybook/react-vite";
import { Section, SwatchGrid } from "./Swatches";

/**
 * Design System → Foundations → Colors. The full token palette as swatches, grouped by
 * role. Flip the theme toolbar (dark ⇄ light "Paper") to see every token in both themes —
 * the values are read live from the CSS variables, so this IS the source of truth.
 */
const meta: Meta = {
  title: "Design System/Foundations/Colors",
  parameters: { layout: "fullscreen" },
  tags: ["autodocs"],
};
export default meta;

type Story = StoryObj;

export const Palette: Story = {
  render: () => (
    <div style={{ maxWidth: 1000 }}>
      <Section title="Surfaces">
        <SwatchGrid
          vars={[
            { cssVar: "--background", label: "Background", note: "app canvas (--bg)" },
            { cssVar: "--bg-tint", label: "Background tint", note: "--bg-tint" },
            { cssVar: "--card", label: "Card / surface", note: "--surface" },
            { cssVar: "--surface-2", label: "Surface 2", note: "--surface-2" },
            { cssVar: "--surface-hover", label: "Surface hover", note: "--surface-hover" },
            { cssVar: "--popover", label: "Popover / elevated", note: "--elevated" },
          ]}
        />
      </Section>

      <Section title="Text (ink)">
        <SwatchGrid
          vars={[
            { cssVar: "--foreground", label: "Foreground", note: "--ink" },
            { cssVar: "--ink-soft", label: "Ink soft", note: "--ink-soft" },
            { cssVar: "--muted-foreground", label: "Muted foreground", note: "--ink-mute" },
            { cssVar: "--ink-faint", label: "Ink faint (placeholders)", note: "--ink-faint" },
          ]}
        />
      </Section>

      <Section title="Primary — terracotta (the CTA)">
        <SwatchGrid
          vars={[
            { cssVar: "--primary", label: "Primary", note: "--accent (terracotta)" },
            { cssVar: "--primary-hover", label: "Primary hover", note: "--accent-hover" },
            { cssVar: "--primary-press", label: "Primary press", note: "--accent-press" },
            { cssVar: "--primary-soft", label: "Primary soft", note: "--accent-soft" },
            { cssVar: "--primary-foreground", label: "On primary", note: "--accent-ink" },
          ]}
        />
      </Section>

      <Section title="Secondary brand — verdigris (used scarcely)">
        <SwatchGrid
          vars={[
            { cssVar: "--secondary-brand", label: "Secondary brand", note: "--accent-2 (verdigris)" },
            { cssVar: "--secondary-brand-hover", label: "Hover", note: "--accent-2-hover" },
            { cssVar: "--secondary-brand-soft", label: "Soft", note: "--accent-2-soft" },
            { cssVar: "--secondary-brand-foreground", label: "On verdigris", note: "--accent-2-ink" },
          ]}
        />
      </Section>

      <Section title="Neutral fills (shadcn secondary / muted / accent — NOT brand)">
        <SwatchGrid
          vars={[
            { cssVar: "--secondary", label: "Secondary (neutral)", note: "neutral button fill" },
            { cssVar: "--muted", label: "Muted", note: "muted block" },
            { cssVar: "--accent", label: "Accent (neutral hover)", note: "hover fill — NOT terracotta" },
          ]}
        />
      </Section>

      <Section title="Semantic status">
        <SwatchGrid
          vars={[
            { cssVar: "--success", label: "Success", note: "--ok" },
            { cssVar: "--warn", label: "Warn (new)", note: "--warn" },
            { cssVar: "--destructive", label: "Destructive", note: "--danger" },
            { cssVar: "--info", label: "Info", note: "--info" },
          ]}
        />
      </Section>

      <Section title="Lines & focus">
        <SwatchGrid
          vars={[
            { cssVar: "--border", label: "Border", note: "--line" },
            { cssVar: "--line-strong", label: "Border strong", note: "--line-strong" },
            { cssVar: "--input", label: "Input border", note: "--line-input" },
            { cssVar: "--ring", label: "Focus ring", note: "--ring" },
          ]}
        />
      </Section>

      <Section title="Entity-type palette (knowledge graph)">
        <SwatchGrid
          vars={[
            { cssVar: "--chart-1", label: "Organization", note: "terracotta" },
            { cssVar: "--chart-2", label: "Project", note: "verdigris" },
            { cssVar: "--chart-3", label: "Person", note: "ochre" },
            { cssVar: "--chart-4", label: "Concept", note: "plum" },
            { cssVar: "--chart-5", label: "Event", note: "olive" },
          ]}
        />
      </Section>

      <Section title="Location vocabulary (honest hosting badge)">
        <SwatchGrid
          vars={[
            { cssVar: "--loc-local", label: "Local", note: "on your machine (terracotta)" },
            { cssVar: "--loc-self", label: "Self-hosted", note: "your own cloud (neutral)" },
            { cssVar: "--loc-remote", label: "Managed", note: "we host it (verdigris)" },
          ]}
        />
      </Section>
    </div>
  ),
};
