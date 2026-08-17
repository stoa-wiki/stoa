import type { Meta, StoryObj } from "@storybook/react-vite";
import { AlertTriangle, Info } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "./alert";
import { Progress } from "./progress";
import { Separator } from "./separator";
import { Skeleton } from "./skeleton";

/**
 * UI → Feedback. Alert, Progress, Skeleton, Separator — the status/loading vocabulary
 * (ingest progress, review notices, loading placeholders).
 */
const meta: Meta = {
  title: "UI/Feedback",
  tags: ["autodocs"],
  parameters: { layout: "padded" },
};
export default meta;
type Story = StoryObj;

export const Alerts: Story = {
  render: () => (
    <div className="flex max-w-lg flex-col gap-4">
      <Alert>
        <Info />
        <AlertTitle>3 documents awaiting review</AlertTitle>
        <AlertDescription>Open the Activity panel to approve what stoa extracted.</AlertDescription>
      </Alert>
      <Alert variant="destructive">
        <AlertTriangle />
        <AlertTitle>Ingest failed</AlertTitle>
        <AlertDescription>
          The LLM provider returned an error. Your source is safe; retry when ready.
        </AlertDescription>
      </Alert>
    </div>
  ),
};

export const ProgressBar: Story = {
  render: () => (
    <div className="flex max-w-sm flex-col gap-3">
      <Progress value={30} />
      <Progress value={70} />
      <Progress value={100} />
    </div>
  ),
};

export const Loading: Story = {
  render: () => (
    <div className="flex max-w-sm flex-col gap-3">
      <Skeleton className="h-6 w-2/3" />
      <Skeleton className="h-4 w-full" />
      <Skeleton className="h-4 w-5/6" />
    </div>
  ),
};

export const SeparatorStory: Story = {
  name: "Separator",
  render: () => (
    <div className="max-w-sm text-sm">
      <p>Above the line</p>
      <Separator className="my-3" />
      <p>Below the line</p>
    </div>
  ),
};
