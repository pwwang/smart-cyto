import { describe, it, expect } from "vitest";
import { clampWidth, shouldShowMore } from "./geometry";

describe("clampWidth", () => {
  it("raises a width below the minimum", () => {
    expect(clampWidth(200, 256, 560)).toBe(256);
  });

  it("lowers a width above the maximum", () => {
    expect(clampWidth(700, 256, 560)).toBe(560);
  });

  it("leaves a width in range untouched", () => {
    expect(clampWidth(384, 256, 560)).toBe(384);
  });

  it("keeps fractional values rather than rounding them", () => {
    expect(clampWidth(300.5, 256, 560)).toBe(300.5);
    expect(clampWidth(600.5, 256, 560)).toBe(560);
  });

  it("accepts the exact bounds", () => {
    expect(clampWidth(256, 256, 560)).toBe(256);
    expect(clampWidth(560, 256, 560)).toBe(560);
  });
});

describe("shouldShowMore", () => {
  it("is hidden when the content fits", () => {
    expect(shouldShowMore(500, 400, 0)).toBe(false);
    expect(shouldShowMore(500, 500, 0)).toBe(false);
  });

  it("is shown when the content overflows at the top", () => {
    expect(shouldShowMore(500, 1000, 0)).toBe(true);
  });

  it("is shown when the content overflows mid-list", () => {
    expect(shouldShowMore(500, 1000, 250)).toBe(true);
  });

  it("is hidden once scrolled to the bottom", () => {
    expect(shouldShowMore(500, 1000, 500)).toBe(false);
  });

  it("tolerates sub-pixel remaining travel at the bottom", () => {
    expect(shouldShowMore(500, 1000, 499.6)).toBe(false);
  });
});
