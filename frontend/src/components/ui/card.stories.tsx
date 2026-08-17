import type { Meta, StoryObj } from "@storybook/react-vite";
import { Button } from "./button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "./card";

/**
 * UI → Card. The raised "paper" surface — the brain tile, the composer shell, settings
 * panels all build on it. Reads as lit material (edge highlight + shadow) via the tokens.
 */
const meta = {
  title: "UI/Card",
  component: Card,
  tags: ["autodocs"],
  parameters: { layout: "padded" },
} satisfies Meta<typeof Card>;
export default meta;
type Story = StoryObj<typeof meta>;

export const BrainTile: Story = {
  render: () => (
    <Card className="max-w-sm">
      <CardHeader>
        <CardTitle className="font-display text-lg">Product & Strategy</CardTitle>
        <CardDescription>
          Meeting notes, specs, and competitive research for the launch.
        </CardDescription>
        <CardAction>
          <Button variant="ghost" size="sm">
            Open
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent>
        <div className="flex gap-4 text-xs text-muted-foreground">
          <span>24 sources</span>
          <span>142 entities</span>
          <span>388 claims</span>
        </div>
      </CardContent>
      <CardFooter className="text-xs text-muted-foreground">Updated 2 hours ago</CardFooter>
    </Card>
  ),
};

export const Simple: Story = {
  render: () => (
    <Card className="max-w-sm">
      <CardHeader>
        <CardTitle>Card title</CardTitle>
        <CardDescription>A short supporting description.</CardDescription>
      </CardHeader>
      <CardContent>Body content lives here.</CardContent>
    </Card>
  ),
};
