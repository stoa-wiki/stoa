import type { Preview } from "@storybook/react-vite";
import { withThemeByClassName } from "@storybook/addon-themes";
import "../src/index.css";

/**
 * Global preview config. Loads the real design-system tokens (index.css) so every
 * story renders with the actual palette, and installs a dark/light theme-switcher
 * toolbar (the same `.dark` class the app + useTheme() toggle). Every story is thus
 * viewable in BOTH themes from the toolbar.
 */
const preview: Preview = {
  parameters: {
    controls: {
      matchers: { color: /(background|color)$/i, date: /Date$/i },
    },
    // A neutral canvas per theme so the token surfaces read correctly. The `.dark`
    // class is applied to <html> by the decorator; these backgrounds match --background.
    backgrounds: { disable: true },
    a11y: {
      // Run axe checks but don't fail the story render — surface issues in the panel.
      test: "todo",
    },
    layout: "centered",
    options: {
      storySort: {
        order: ["Design System", ["Introduction", "Foundations"], "UI", "Patterns"],
      },
    },
  },
  initialGlobals: {
    theme: "dark",
  },
  decorators: [
    withThemeByClassName({
      themes: { dark: "dark", light: "" },
      defaultTheme: "dark",
      parentSelector: "html",
    }),
    // Paint the Storybook canvas with the token background so light/dark read true.
    (Story) => (
      <div
        style={{
          background: "var(--background)",
          color: "var(--foreground)",
          minHeight: "100%",
          width: "100%",
          padding: "1.5rem",
          fontFamily: "var(--font-sans)",
        }}
      >
        <Story />
      </div>
    ),
  ],
};

export default preview;
