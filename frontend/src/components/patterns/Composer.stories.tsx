import type { Meta, StoryObj } from "@storybook/react-vite";
import { Brain, Cpu } from "lucide-react";
import { Composer, ContextPill } from "./Composer";

/**
 * Patterns → Composer. stoa's one central input (Home + Interact share it). A big rounded
 * "paper" field with a terracotta focus ring, inline context pills (brain · model), and the
 * "+" ingest gesture. Presentational shell — wiring later connects it to the ask stream + real
 * brain/model state.
 */
const meta = {
  title: "Patterns/Composer",
  component: Composer,
  tags: ["autodocs"],
  parameters: { layout: "padded" },
} satisfies Meta<typeof Composer>;
export default meta;
type Story = StoryObj<typeof meta>;

export const Default: Story = {
  render: () => (
    <div style={{ maxWidth: 640 }}>
      <Composer
        contextPills={
          <>
            <ContextPill>
              <Brain className="size-3.5" /> AI Reading Notes
            </ContextPill>
            <ContextPill>
              <Cpu className="size-3.5" /> Claude Opus 4.8
            </ContextPill>
          </>
        }
      />
    </div>
  ),
};

export const Bare: Story = {
  render: () => (
    <div style={{ maxWidth: 640 }}>
      <Composer placeholder="Ask anything about your knowledge…" />
    </div>
  ),
};

/** Wired: the animated typing-placeholder overlay + the real in-place file picker (surfaces 3+4).
 *  Unfocused + empty → the rAF typewriter cycles the sample prompts with the pulse caret. */
export const Wired: Story = {
  render: () => (
    <div style={{ maxWidth: 640 }}>
      <Composer
        onSubmit={(q) => console.log("ask", q)}
        onAddFiles={(files) => console.log("files", files.map((f) => f.name))}
        placeholder="Ask AI Reading Notes…"
        contextPills={
          <>
            <ContextPill>
              <Brain className="size-3.5" /> AI Reading Notes
            </ContextPill>
            <ContextPill>
              <Cpu className="size-3.5" /> Claude Opus 4.8
            </ContextPill>
          </>
        }
      />
    </div>
  ),
};
