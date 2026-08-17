import "@testing-library/jest-dom/vitest";

/*
 * jsdom doesn't implement a few DOM APIs that Radix UI (Select, Popover,
 * Dialog) and cmdk rely on. Polyfill them so component tests can exercise the
 * real open/close/scroll behavior instead of failing on missing methods.
 */
if (!Element.prototype.hasPointerCapture) {
  Element.prototype.hasPointerCapture = () => false;
}
if (!Element.prototype.setPointerCapture) {
  Element.prototype.setPointerCapture = () => {};
}
if (!Element.prototype.releasePointerCapture) {
  Element.prototype.releasePointerCapture = () => {};
}
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}

if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}
