import { describe, expect, it } from "vitest";
import { computePinned, STICKY_CAP, type RequestGeometry } from "./sticky-requests";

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
