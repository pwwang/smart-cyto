import { describe, expect, it } from "vitest";
import { isQuiet, isStale, QUIET_MS, STALE_MS, shouldReplace } from "./session-sync";

describe("shouldReplace", () => {
  it("takes the server list only when it has more messages", () => {
    expect(shouldReplace(0, 1)).toBe(true);
    expect(shouldReplace(3, 5)).toBe(true);
  });

  it("leaves a live stream alone on an equal or shorter server list", () => {
    expect(shouldReplace(5, 5)).toBe(false);
    expect(shouldReplace(5, 4)).toBe(false);
    expect(shouldReplace(0, 0)).toBe(false);
  });
});

describe("isStale", () => {
  it("is stale after two silent minutes of a running agent", () => {
    expect(isStale(1_000, 1_000 + STALE_MS, true)).toBe(true);
    expect(isStale(1_000, 1_000 + STALE_MS - 1, true)).toBe(false);
  });

  it("is never stale when no run is in flight", () => {
    expect(isStale(1_000, 1_000 + STALE_MS * 10, false)).toBe(false);
  });

  it("counts from the last observed event, not the run's start", () => {
    const now = 1_000_000;
    expect(isStale(now - STALE_MS / 2, now, true)).toBe(false);
  });
});

describe("isQuiet", () => {
  it("is never quiet when no run is in flight", () => {
    expect(isQuiet(false, 1_000 + QUIET_MS * 10, 1_000)).toBe(false);
  });

  it("stays quiet false just under the threshold and turns true at or over it", () => {
    expect(isQuiet(true, 1_000 + QUIET_MS - 1, 1_000)).toBe(false);
    expect(isQuiet(true, 1_000 + QUIET_MS, 1_000)).toBe(true);
    expect(isQuiet(true, 1_000 + QUIET_MS + 500, 1_000)).toBe(true);
  });

  it("resets when an event arrives now", () => {
    const now = 1_000_000;
    expect(isQuiet(true, now, now)).toBe(false);
    expect(isQuiet(true, now, now - QUIET_MS)).toBe(true);
  });
});
