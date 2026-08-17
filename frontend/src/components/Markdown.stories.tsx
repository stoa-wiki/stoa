import type { Meta, StoryObj } from "@storybook/react-vite";
import { fn } from "storybook/test";
import { MemoryRouter } from "react-router-dom";
import { Markdown } from "./Markdown";
import { AnswerBlock } from "@/views/brain/InteractTab";
import type { SourceProvenance } from "@/api/types";

/**
 * Patterns → Cited Answer. The experience: a chat answer whose inline `[n]` markers are
 * CLICKABLE citations. {@link Markdown} renders `[n]` as literal text by default (raw-source views
 * stay byte-identical); pass `onCiteClick` and each `[n]` becomes a focusable terracotta
 * {@link CiteMarker} button that fires the citation number. In the real app, {@link AnswerBlock}
 * wires that click to scroll + flash the matching Sources row.
 *
 * Every story is viewable in BOTH light and dark from the toolbar theme switcher (the global
 * `withThemeByClassName` decorator in `.storybook/preview.tsx` toggles the `.dark` class) — no
 * per-story theming needed.
 */
const meta: Meta<typeof Markdown> = {
  title: "Patterns/Cited Answer",
  component: Markdown,
  tags: ["autodocs"],
  parameters: { layout: "padded" },
  args: { onCiteClick: fn() },
};
export default meta;
type Story = StoryObj<typeof Markdown>;

// A realistic streamed answer: several `[n]` markers across prose + a bullet list, including a
// multi-digit marker (`[12]`) and adjacent markers (`[2][3]`) so the story exercises the parser.
const ANSWER = `The Q3 launch slipped by two weeks after the vendor security review flagged a
blocker [1]. The revised date was ratified at the October all-hands [2], and marketing confirmed
the campaign assets were ready regardless [3].

Key decisions from that meeting:

- Freeze scope on the current milestone [2][3]
- Move the vendor re-review earlier in the next cycle [1]
- Track the follow-up items in the shared roadmap [12]

Note that \`arr[1]\` inside inline code is deliberately **not** treated as a citation.`;

/**
 * The core opt-in: prose with clickable `[n]` markers. Click a marker and the `onCiteClick`
 * action fires with the citation number (watch the Actions panel). Multi-digit `[12]` and adjacent
 * `[2][3]` markers both render as separate chips; `arr[1]` inside code stays literal.
 */
export const ClickableCitations: Story = {
  render: (args) => (
    <div className="max-w-prose">
      <Markdown onCiteClick={args.onCiteClick}>{ANSWER}</Markdown>
    </div>
  ),
};

/**
 * The default (no `onCiteClick`): every `[n]` stays LITERAL text — byte-identical to the raw
 * source. This is what a SourceView / raw-markdown consumer renders, so citations never become
 * accidental buttons where there's no jump target.
 */
export const PlainMarkers: Story = {
  parameters: { controls: { disable: true } },
  render: () => (
    <div className="max-w-prose">
      <Markdown>{ANSWER}</Markdown>
    </div>
  ),
};

// A two-document Sources fixture whose `n[]` mapping is intentionally NON-trivial: document #1
// (list ordinal 1) backs citation markers [1] AND [3]; document #2 backs [2]. So clicking the
// inline `[3]` must scroll+flash the FIRST row (the doc whose `n` includes 3) — never the 3rd row —
// which is exactly the correctness point (`data-cite-n~="n"`, not the visible ordinal).
const SOURCES: SourceProvenance[] = [
  {
    n: [1, 3],
    source_id: "src-launch-retro",
    source_title: "Q3 Launch Retrospective.pdf",
    brain_name: "Product",
    brain_id: "brain-product",
    stoa_url: "",
  },
  {
    n: [2],
    source_id: "src-allhands",
    source_title: "October All-Hands Notes.md",
    brain_name: "Product",
    brain_id: "brain-product",
    stoa_url: "",
  },
];

/**
 * The FULL cited-answer experience: {@link AnswerBlock} renders the clickable-marker prose ABOVE the
 * hotlinked Sources list and wires the real scroll + flash. Click an inline `[n]` and the matching
 * source row scrolls into view and pulses (`.cite-target-flash`). Clicking `[3]` jumps to the FIRST
 * row — the doc that backs citation 3 — proving markers map by `data-cite-n`, not row position.
 *
 * `AnswerBlock`'s child `SourcesBlock` uses `useNavigate`, so this story is wrapped in a
 * `MemoryRouter` decorator (the app-level router is not needed). The `onCiteClick` handler is owned
 * internally by `AnswerBlock`, so there's no action arg here — the visible effect IS the demo.
 */
export const FullExperienceWithSources: StoryObj = {
  parameters: { controls: { disable: true }, layout: "padded" },
  decorators: [
    (Story) => (
      <MemoryRouter>
        <div className="max-w-[760px]">
          <Story />
        </div>
      </MemoryRouter>
    ),
  ],
  render: () => (
    <AnswerBlock
      text={ANSWER}
      streaming={false}
      status="done"
      errorMessage=""
      embedderNote=""
      retrievalNote=""
      citations={[]}
      sources={SOURCES}
      gapNote=""
      trace={null}
      onRetry={() => {}}
    />
  ),
};
