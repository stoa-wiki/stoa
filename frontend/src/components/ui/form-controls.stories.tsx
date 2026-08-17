import type { Meta, StoryObj } from "@storybook/react-vite";
import { useState } from "react";
import { Checkbox } from "./checkbox";
import { Input } from "./input";
import { Label } from "./label";
import { Slider } from "./slider";
import { Switch } from "./switch";
import { Textarea } from "./textarea";

/**
 * UI → Form controls. Input, Textarea, Label, Checkbox, Switch, Slider — the settings +
 * composer building blocks. Focus states use the terracotta ring token.
 */
const meta: Meta = {
  title: "UI/Form Controls",
  tags: ["autodocs"],
  parameters: { layout: "padded" },
};
export default meta;
type Story = StoryObj;

export const TextInput: Story = {
  render: () => (
    <div className="flex max-w-sm flex-col gap-2">
      <Label htmlFor="brain-name">Brain name</Label>
      <Input id="brain-name" placeholder="e.g. AI Reading Notes" />
    </div>
  ),
};

export const TextArea: Story = {
  render: () => (
    <div className="flex max-w-md flex-col gap-2">
      <Label htmlFor="ask">Ask stoa</Label>
      <Textarea id="ask" placeholder="Ask anything about your knowledge…" rows={4} />
    </div>
  ),
};

export const CheckboxAndSwitch: Story = {
  render: function Render() {
    const [checked, setChecked] = useState(true);
    const [on, setOn] = useState(false);
    return (
      <div className="flex flex-col gap-6">
        <label className="flex items-center gap-2 text-sm">
          <Checkbox checked={checked} onCheckedChange={(v) => setChecked(Boolean(v))} />
          Review before saving to the brain
        </label>
        <label className="flex items-center gap-2 text-sm">
          <Switch checked={on} onCheckedChange={setOn} />
          Auto-write (let MCP clients add without review)
        </label>
      </div>
    );
  },
};

export const SliderControl: Story = {
  render: () => (
    <div className="max-w-sm">
      <Label className="mb-3 block">Retrieval breadth</Label>
      <Slider defaultValue={[8]} min={1} max={20} step={1} />
    </div>
  ),
};

export const Disabled: Story = {
  render: () => (
    <div className="flex max-w-sm flex-col gap-2">
      <Label htmlFor="disabled-input">Disabled input</Label>
      <Input id="disabled-input" placeholder="Unavailable" disabled />
    </div>
  ),
};
