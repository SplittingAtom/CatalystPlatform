import { describe, expect, it } from "vitest";
import { INLINE_FLOOR_PX, applyFrameSizing, frameSizing } from "../src/query/sizing";

describe("frameSizing", () => {
  it("fits content under a flexible maxHeight (Kobe chat card)", () => {
    expect(frameSizing({ displayMode: "inline", containerDimensions: { width: 600, maxHeight: 720 } })).toEqual({ mode: "fit", maxHeight: 720 });
  });
  it("fills a fixed-height frame, fullscreen, or an unsized host", () => {
    expect(frameSizing({ displayMode: "inline", containerDimensions: { height: 800 } })).toEqual({ mode: "fill" });
    expect(frameSizing({ displayMode: "fullscreen", containerDimensions: { maxHeight: 4000 } })).toEqual({ mode: "fill" });
    expect(frameSizing({ displayMode: "inline" })).toEqual({ mode: "fill" });
    expect(frameSizing(undefined)).toEqual({ mode: "fill" });
  });
  it("ignores an unusable maxHeight and never caps below the floor", () => {
    expect(frameSizing({ containerDimensions: { maxHeight: 0 } })).toEqual({ mode: "fill" });
    expect(frameSizing({ containerDimensions: { maxHeight: Number.NaN } })).toEqual({ mode: "fill" });
    expect(frameSizing({ containerDimensions: { maxHeight: 300 } })).toEqual({ mode: "fit", maxHeight: INLINE_FLOOR_PX });
  });
});

describe("applyFrameSizing", () => {
  it("sets and clears data-sizing and --frame-max-height", () => {
    const root = document.documentElement;
    applyFrameSizing(root, { mode: "fit", maxHeight: 720 });
    expect(root.dataset["sizing"]).toBe("fit");
    expect(root.style.getPropertyValue("--frame-max-height")).toBe("720px");
    applyFrameSizing(root, { mode: "fill" });
    expect(root.dataset["sizing"]).toBeUndefined();
    expect(root.style.getPropertyValue("--frame-max-height")).toBe("");
  });
});
