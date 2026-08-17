import type { Meta, StoryObj } from "@storybook/react-vite";
import { Bold, Italic, Underline } from "lucide-react";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "./accordion";
import { Button } from "./button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "./select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./tabs";
import { Toggle } from "./toggle";
import { ToggleGroup, ToggleGroupItem } from "./toggle-group";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "./tooltip";

/**
 * UI → Navigation & selection. Tabs, ToggleGroup (the Wiki view-switcher's base), Select,
 * Accordion (the "how it works" dive-deeper), Tooltip. These back the reworked IA.
 */
const meta: Meta = {
  title: "UI/Navigation & Selection",
  tags: ["autodocs"],
  parameters: { layout: "padded" },
};
export default meta;
type Story = StoryObj;

export const TabsStory: Story = {
  name: "Tabs (Interact · Wiki · Settings)",
  render: () => (
    <Tabs defaultValue="interact" className="w-[420px]">
      <TabsList>
        <TabsTrigger value="interact">Interact</TabsTrigger>
        <TabsTrigger value="wiki">Wiki</TabsTrigger>
        <TabsTrigger value="settings">Settings</TabsTrigger>
      </TabsList>
      <TabsContent value="interact" className="pt-3 text-sm text-muted-foreground">
        Ingest or chat — the two-way landing.
      </TabsContent>
      <TabsContent value="wiki" className="pt-3 text-sm text-muted-foreground">
        Pages, concepts, and the graph.
      </TabsContent>
      <TabsContent value="settings" className="pt-3 text-sm text-muted-foreground">
        Models, providers, sharing.
      </TabsContent>
    </Tabs>
  ),
};

export const ToggleGroupStory: Story = {
  name: "ToggleGroup (view-switcher base)",
  render: () => (
    <ToggleGroup type="single" defaultValue="overview" variant="outline">
      <ToggleGroupItem value="overview">Overview</ToggleGroupItem>
      <ToggleGroupItem value="pages">Pages</ToggleGroupItem>
      <ToggleGroupItem value="concepts">Concepts</ToggleGroupItem>
      <ToggleGroupItem value="graph">Graph</ToggleGroupItem>
    </ToggleGroup>
  ),
};

export const ToggleStory: Story = {
  name: "Toggle (formatting)",
  render: () => (
    <div className="flex gap-1">
      <Toggle aria-label="Bold"><Bold /></Toggle>
      <Toggle aria-label="Italic"><Italic /></Toggle>
      <Toggle aria-label="Underline"><Underline /></Toggle>
    </div>
  ),
};

export const SelectStory: Story = {
  name: "Select (model picker)",
  render: () => (
    <Select defaultValue="opus">
      <SelectTrigger className="w-[240px]">
        <SelectValue placeholder="Choose a model" />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="opus">Claude Opus 4.8</SelectItem>
        <SelectItem value="sonnet">Claude Sonnet</SelectItem>
        <SelectItem value="titan">Titan Embed v2</SelectItem>
      </SelectContent>
    </Select>
  ),
};

export const AccordionStory: Story = {
  name: "Accordion (capability cards)",
  render: () => (
    <Accordion type="single" collapsible className="w-[460px]">
      <AccordionItem value="ingest">
        <AccordionTrigger>Ingest</AccordionTrigger>
        <AccordionContent>Drop in documents; stoa denoises and extracts structure.</AccordionContent>
      </AccordionItem>
      <AccordionItem value="understand">
        <AccordionTrigger>Understand</AccordionTrigger>
        <AccordionContent>An LLM builds a maintained knowledge graph + cited wiki pages.</AccordionContent>
      </AccordionItem>
      <AccordionItem value="reach">
        <AccordionTrigger>Reach</AccordionTrigger>
        <AccordionContent>Hybrid retrieval powers chat — in stoa or any MCP client.</AccordionContent>
      </AccordionItem>
    </Accordion>
  ),
};

export const TooltipStory: Story = {
  name: "Tooltip",
  render: () => (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button variant="outline">Hover me</Button>
        </TooltipTrigger>
        <TooltipContent>Connect stoa to your tools (MCP)</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  ),
};
