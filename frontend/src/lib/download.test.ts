import { afterEach, describe, expect, it, vi } from "vitest";
import { downloadBlob, downloadJson } from "./download";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("downloadBlob", () => {
  it("creates an anchor with the given filename and clicks it to download the blob", () => {
    const createUrl = vi.fn(() => "blob:mock-url");
    const revokeUrl = vi.fn();
    // jsdom doesn't implement the object-URL API — install spies for the happy path.
    (URL as unknown as { createObjectURL: unknown }).createObjectURL = createUrl;
    (URL as unknown as { revokeObjectURL: unknown }).revokeObjectURL = revokeUrl;
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    const blob = new Blob(["hello"], { type: "application/zip" });
    downloadBlob(blob, "research.zip");

    expect(createUrl).toHaveBeenCalledWith(blob);
    expect(click).toHaveBeenCalledTimes(1);
    // The anchor is cleaned up after the click (no leftover in the DOM) + the URL is revoked.
    expect(document.querySelector("a[download]")).toBeNull();
    expect(revokeUrl).toHaveBeenCalledWith("blob:mock-url");
  });

  it("degrades to a no-op (never throws) when the object-URL API is unavailable", () => {
    // Simulate a non-browser environment (the guarded catch path).
    (URL as unknown as { createObjectURL: unknown }).createObjectURL = undefined;
    expect(() => downloadBlob(new Blob(["x"]), "x.zip")).not.toThrow();
  });
});

describe("downloadJson", () => {
  it("serializes the doc to a JSON blob and downloads it under the filename", () => {
    const createUrl = vi.fn((_blob: Blob) => "blob:mock-url");
    (URL as unknown as { createObjectURL: unknown }).createObjectURL = createUrl;
    (URL as unknown as { revokeObjectURL: unknown }).revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    downloadJson("graph.jsonld", { "@graph": [] });

    expect(createUrl).toHaveBeenCalledTimes(1);
    const blob = createUrl.mock.calls[0][0];
    expect(blob).toBeInstanceOf(Blob);
    expect(blob.type).toBe("application/ld+json");
  });
});
