import { describe, expect, it } from "vitest";
import {
  computePinned,
  computePinnedIndexed,
  computeRailMarkers,
  STICKY_CAP,
  type IndexedRequest,
  type RequestGeometry,
} from "./sticky-requests";

/** Seven requests of 60px each, 100px apart, laid out in the container's coordinates. */
function sevenAt(scrollTop: number): RequestGeometry[] {
  return [0, 1, 2, 3, 4, 5, 6].map((i) => ({
    id: `r${i + 1}`,
    top: i * 100 - scrollTop,
    bottom: i * 100 + 60 - scrollTop,
  }));
}

describe("computePinned", () => {
  it("pins nothing while the transcript sits at the top", () => {
    const { pinned, visible, hiddenCount } = computePinned(sevenAt(0));

    expect(pinned).toEqual([]);
    expect(visible).toEqual([]);
    expect(hiddenCount).toBe(0);
  });

  it("does not pin a request whose bottom is still at the viewport top", () => {
    // r1 ends exactly at the top edge — still fully visible.
    const { pinned } = computePinned([
      { id: "r1", top: -60, bottom: 0 },
      { id: "r2", top: 40, bottom: 100 },
    ]);

    expect(pinned).toEqual([]);
  });

  it("pins each request as scrolling pushes it past the top", () => {
    // At scrollTop 200: r1 ends at -140, r2 at -40, r3 at 60.
    const { pinned, visible } = computePinned(sevenAt(200));

    expect(pinned.map((p) => p.id)).toEqual(["r1", "r2"]);
    expect(visible.map((p) => p.id)).toEqual(["r1", "r2"]);
    expect(pinned.map((p) => p.label)).toEqual(["1 of 7", "2 of 7"]);
  });

  it("labels the last request as the last one", () => {
    const { pinned } = computePinned(sevenAt(1000));

    expect(pinned).toHaveLength(7);
    expect(pinned.at(-1)).toEqual({ id: "r7", label: "7 of 7" });
  });

  it(`caps the visible stack at ${STICKY_CAP} and counts the rest`, () => {
    const { pinned, visible, hiddenCount } = computePinned(sevenAt(600));

    expect(pinned.map((p) => p.id)).toEqual(["r1", "r2", "r3", "r4", "r5", "r6"]);
    expect(visible.map((p) => p.id)).toEqual(["r4", "r5", "r6"]);
    expect(hiddenCount).toBe(3);
  });

  it("unpins again when scrolling back up", () => {
    expect(computePinned(sevenAt(600)).visible.map((p) => p.id)).toEqual([
      "r4",
      "r5",
      "r6",
    ]);

    const backUp = computePinned(sevenAt(200));

    expect(backUp.visible.map((p) => p.id)).toEqual(["r1", "r2"]);
    expect(backUp.hiddenCount).toBe(0);
  });

  it("has no labels to invent for an empty transcript", () => {
    expect(computePinned([])).toEqual({ pinned: [], visible: [], hiddenCount: 0 });
  });
});

describe("computePinnedIndexed", () => {
  it("pins unloaded prompts before the first loaded prompt and counts the whole index", () => {
    const requests: IndexedRequest[] = [
      { id: "r1" },
      { id: "r2" },
      { id: "r3", bottom: 120 },
      { id: "r4", bottom: 260 },
    ];

    const { pinned, visible, hiddenCount } = computePinnedIndexed(requests, 0);

    expect(pinned).toEqual([
      { id: "r1", label: "1 of 4" },
      { id: "r2", label: "2 of 4" },
    ]);
    expect(visible).toEqual(pinned);
    expect(hiddenCount).toBe(0);
  });

  it("does not pin a loaded prompt below the viewport or an unloaded prompt after the first loaded one", () => {
    const requests: IndexedRequest[] = [
      { id: "r1" },
      { id: "r2", bottom: 50 },
      { id: "r3" },
      { id: "r4", bottom: 200 },
    ];

    const { pinned } = computePinnedIndexed(requests, 50);

    expect(pinned).toEqual([{ id: "r1", label: "1 of 4" }]);
  });

  it("combines unloaded earlier prompts and scrolled-past loaded prompts with cap/pill arithmetic", () => {
    const requests: IndexedRequest[] = [
      { id: "r1" },
      { id: "r2" },
      { id: "r3" },
      { id: "r4", bottom: -120 },
      { id: "r5", bottom: -20 },
      { id: "r6", bottom: 180 },
      { id: "r7", bottom: 380 },
    ];

    const { pinned, visible, hiddenCount } = computePinnedIndexed(requests, 0);

    expect(pinned.map((p) => p.id)).toEqual(["r1", "r2", "r3", "r4", "r5"]);
    expect(visible).toEqual([
      { id: "r3", label: "3 of 7" },
      { id: "r4", label: "4 of 7" },
      { id: "r5", label: "5 of 7" },
    ]);
    expect(hiddenCount).toBe(5 - STICKY_CAP);
  });

  it("returns empty results for an empty index", () => {
    expect(computePinnedIndexed([])).toEqual({
      pinned: [],
      visible: [],
      hiddenCount: 0,
    });
  });
});

describe("computeRailMarkers", () => {
  it("gives unloaded prompts a minimum tick separation near the top of the rail", () => {
    const tall = computeRailMarkers({
      prompts: [{ id: "r1" }, { id: "r2" }, { id: "r3" }],
      scrollTop: 0,
      viewportHeight: 500,
      scrollHeight: 1000,
      railHeight: 500, // 45% = 225 -> desired span (3 - 1) * 6 = 12
    });
    expect(tall.map((m) => m.y)).toEqual([3, 9, 15]);
    expect(tall.every((m) => !m.loaded && !m.active)).toBe(true);

    const short = computeRailMarkers({
      prompts: [{ id: "r1" }, { id: "r2" }],
      scrollTop: 0,
      viewportHeight: 200,
      scrollHeight: 1000,
      railHeight: 200, // desired span max(8, 6) = 8
    });
    expect(short.map((m) => m.y)).toEqual([4, 12]);
  });

  it("keeps eight unloaded ticks at least 6px apart and above 45% of a 379px rail", () => {
    const prompts = Array.from({ length: 8 }, (_, i) => ({ id: `r${i + 1}` }));
    const markers = computeRailMarkers({
      prompts,
      scrollTop: 0,
      viewportHeight: 379,
      scrollHeight: 2599,
      railHeight: 379,
    });

    for (let i = 1; i < markers.length; i++) {
      expect(markers[i].y - markers[i - 1].y).toBeGreaterThanOrEqual(6);
    }
    expect(markers.at(-1)!.y).toBeLessThan(0.45 * 379);
  });

  it("keeps a single unloaded prompt near the top of the rail", () => {
    const [marker] = computeRailMarkers({
      prompts: [{ id: "r1" }],
      scrollTop: 0,
      viewportHeight: 379,
      scrollHeight: 2599,
      railHeight: 379,
    });

    expect(marker.y).toBeLessThan(18);
  });

  it("returns strictly increasing unloaded positions for a large count on a short rail", () => {
    const prompts = Array.from({ length: 60 }, (_, i) => ({ id: `r${i + 1}` }));
    const markers = computeRailMarkers({
      prompts,
      scrollTop: 0,
      viewportHeight: 60,
      scrollHeight: 2599,
      railHeight: 60,
    });

    for (let i = 1; i < markers.length; i++) {
      expect(markers[i].y).toBeGreaterThan(markers[i - 1].y);
    }
  });

  it("scales loaded prompts by contentY / scrollHeight * railHeight and keeps them below the unloaded segment", () => {
    const markers = computeRailMarkers({
      prompts: [
        { id: "r1" },
        { id: "r2", top: 10, bottom: 50 }, // rawY = 2px -> clamped below 18px earlier segment
        { id: "r3", top: 500, bottom: 540 }, // rawY = 100px
        { id: "r4", top: 1500, bottom: 1540 }, // rawY = 300px
      ],
      scrollTop: 400,
      viewportHeight: 500,
      scrollHeight: 2000,
      railHeight: 400,
    });

    expect(markers[0]).toMatchObject({ id: "r1", loaded: false, active: false, y: 4 });
    expect(markers[1].loaded).toBe(true);
    expect(markers[1].y).toBe(8);
    expect(markers[2]).toMatchObject({ id: "r3", loaded: true, active: true, y: 100 });
    expect(markers[3]).toMatchObject({ id: "r4", loaded: true, active: false, y: 300 });
  });

  it("picks the intersecting loaded prompt nearest viewport top, else the latest loaded prompt above viewport", () => {
    const prompts = [
      { id: "r1", top: 100, bottom: 160 },
      { id: "r2", top: 400, bottom: 460 },
      { id: "r3", top: 1200, bottom: 1260 },
    ];

    // Both r1 and r2 intersect [0, 500] -> r1 is nearest top
    const atTop = computeRailMarkers({
      prompts,
      scrollTop: 0,
      viewportHeight: 500,
      scrollHeight: 2000,
      railHeight: 400,
    });
    expect(atTop.filter((m) => m.active).map((m) => m.id)).toEqual(["r1"]);

    // No prompt intersects [600, 1100] -> latest above viewport is r2
    const between = computeRailMarkers({
      prompts,
      scrollTop: 600,
      viewportHeight: 500,
      scrollHeight: 2000,
      railHeight: 400,
    });
    expect(between.filter((m) => m.active).map((m) => m.id)).toEqual(["r2"]);

    // All prompts below viewport [0, 50] -> first loaded prompt r1 is active
    const allBelow = computeRailMarkers({
      prompts,
      scrollTop: 0,
      viewportHeight: 50,
      scrollHeight: 2000,
      railHeight: 400,
    });
    expect(allBelow.filter((m) => m.active).map((m) => m.id)).toEqual(["r1"]);
  });
});
