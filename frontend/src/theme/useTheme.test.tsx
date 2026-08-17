import { act, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  applyThemeClass,
  readStoredTheme,
  resolveTheme,
  STORAGE_KEY,
  ThemeProvider,
  useTheme,
} from "./useTheme";

/** Control the OS preference the hook reads via matchMedia. */
function mockMatchMedia(prefersDark: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockImplementation((query: string) => ({
      matches: query.includes("dark") ? prefersDark : false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
}

const wrapper = ({ children }: { children: React.ReactNode }) => (
  <ThemeProvider>{children}</ThemeProvider>
);

beforeEach(() => {
  localStorage.clear();
  document.documentElement.classList.remove("dark");
  document.documentElement.removeAttribute("data-theme");
  mockMatchMedia(true);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("resolveTheme", () => {
  it("passes through explicit dark/light", () => {
    expect(resolveTheme("dark", true)).toBe("dark");
    expect(resolveTheme("light", true)).toBe("light");
  });
  it("maps system → OS preference", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
  });
});

describe("applyThemeClass", () => {
  it("adds .dark for dark, removes it for light, and mirrors data-theme", () => {
    applyThemeClass("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    applyThemeClass("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });
});

describe("readStoredTheme — resilient to unavailable storage", () => {
  it("returns null when nothing is stored", () => {
    expect(readStoredTheme()).toBeNull();
  });
  it("returns a valid stored value", () => {
    localStorage.setItem(STORAGE_KEY, "light");
    expect(readStoredTheme()).toBe("light");
  });
  it("ignores a garbage stored value", () => {
    localStorage.setItem(STORAGE_KEY, "chartreuse");
    expect(readStoredTheme()).toBeNull();
  });
  it("does not throw if localStorage.getItem throws", () => {
    const spy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(() => readStoredTheme()).not.toThrow();
    expect(readStoredTheme()).toBeNull();
    spy.mockRestore();
  });
});

describe("useTheme", () => {
  it("defaults to system preference when nothing is stored (OS = dark)", () => {
    mockMatchMedia(true);
    const { result } = renderHook(() => useTheme(), { wrapper });
    expect(result.current.theme).toBe("system");
    expect(result.current.resolvedTheme).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("defaults to system preference (OS = light) → applies light", () => {
    mockMatchMedia(false);
    const { result } = renderHook(() => useTheme(), { wrapper });
    expect(result.current.resolvedTheme).toBe("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("honors a stored explicit choice over system", () => {
    mockMatchMedia(true); // OS dark …
    localStorage.setItem(STORAGE_KEY, "light"); // … but user chose light
    const { result } = renderHook(() => useTheme(), { wrapper });
    expect(result.current.theme).toBe("light");
    expect(result.current.resolvedTheme).toBe("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("toggleTheme flips dark ⇄ light and persists the choice", () => {
    mockMatchMedia(true);
    const { result } = renderHook(() => useTheme(), { wrapper });
    expect(result.current.resolvedTheme).toBe("dark");
    act(() => result.current.toggleTheme());
    expect(result.current.resolvedTheme).toBe("light");
    expect(localStorage.getItem(STORAGE_KEY)).toBe("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    act(() => result.current.toggleTheme());
    expect(result.current.resolvedTheme).toBe("dark");
    expect(localStorage.getItem(STORAGE_KEY)).toBe("dark");
  });

  it("setTheme('system') clears the stored override", () => {
    localStorage.setItem(STORAGE_KEY, "light");
    const { result } = renderHook(() => useTheme(), { wrapper });
    act(() => result.current.setTheme("system"));
    expect(result.current.theme).toBe("system");
    expect(localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it("degrades gracefully when localStorage.setItem throws (still toggles in-memory)", () => {
    mockMatchMedia(true);
    const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota / disabled");
    });
    const { result } = renderHook(() => useTheme(), { wrapper });
    expect(() => act(() => result.current.toggleTheme())).not.toThrow();
    expect(result.current.resolvedTheme).toBe("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    spy.mockRestore();
  });

  it("throws a clear error if used outside the provider", () => {
    // renderHook without the wrapper → the guard fires.
    expect(() => renderHook(() => useTheme())).toThrow(/ThemeProvider/);
  });
});

describe("ThemeToggle interaction (via a consumer)", () => {
  function Consumer() {
    const { resolvedTheme, toggleTheme } = useTheme();
    return (
      <button onClick={toggleTheme}>
        theme:{resolvedTheme}
      </button>
    );
  }
  it("clicking the toggle switches the resolved theme", async () => {
    mockMatchMedia(true);
    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <Consumer />
      </ThemeProvider>,
    );
    expect(screen.getByRole("button")).toHaveTextContent("theme:dark");
    await user.click(screen.getByRole("button"));
    expect(screen.getByRole("button")).toHaveTextContent("theme:light");
  });
});
