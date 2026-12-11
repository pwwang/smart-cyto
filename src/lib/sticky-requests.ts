/**
 * Which request boxes are pinned to the top of the transcript.
 *
 * A request is pinned once it has scrolled past — its bottom is above the
 * scroll viewport's top edge, i.e. above `viewportTop` in the scroll
 * container's own content coordinates. The stack keeps the last few of them
 * (the most recent are the ones a reader still recognises) and counts the rest
 * behind a "+N earlier" pill.
 *
 * Everything here is arithmetic on already-measured geometry, so it is unit
 * testable under jsdom, which has no layout: the caller (the sticky stack)
 * turns `getBoundingClientRect()` into these numbers.
 */

export interface RequestGeometry {
  id: string;
  /** Distance from the top of the scroll container's content to the element's top. */
  top: number;
  /** The same for its bottom — less than `viewportTop` once it is scrolled past. */
  bottom: number;
}

export interface PinnedRequest {
  id: string;
  /** "3 of 7" — its position among the session's requests. */
  label: string;
}

export interface PinnedResult {
  /** Every request scrolled past, oldest first. */
  pinned: PinnedRequest[];
  /** The last `STICKY_CAP` of them — what the collapsed stack shows. */
  visible: PinnedRequest[];
  /** How many `pinned` do not fit in `visible`: the "+N earlier" pill. */
  hiddenCount: number;
}

/** How many pinned requests the collapsed stack shows. */
export const STICKY_CAP = 3;

/**
 * `requests` must be every request in the transcript, in order, so the label
 * counts each one's position among all of them — not just among the pinned.
 * `viewportTop` is the scroller's `scrollTop`: the content coordinate its
 * visible part starts at.
 */
export function computePinned(
  requests: RequestGeometry[],
  viewportTop = 0
): PinnedResult {
  const total = requests.length;
  const pinned = requests
    .map((request, index) => ({ request, index }))
    .filter(({ request }) => request.bottom < viewportTop)
    .map(({ request, index }) => ({
      id: request.id,
      label: `${index + 1} of ${total}`,
    }));

  const visible = pinned.slice(-STICKY_CAP);
  return { pinned, visible, hiddenCount: pinned.length - visible.length };
}

export interface IndexedRequest {
  id: string;
  /** Bottom in the scroller's content coordinates; omitted while its page is unloaded. */
  bottom?: number;
}

export function computePinnedIndexed(
  requests: IndexedRequest[],
  viewportTop = 0
): PinnedResult {
  const total = requests.length;
  const firstLoaded = requests.findIndex((r) => r.bottom !== undefined);
  const firstLoadedIndex = firstLoaded === -1 ? total : firstLoaded;

  const pinned = requests
    .map((request, index) => ({ request, index }))
    .filter(({ request, index }) =>
      request.bottom !== undefined
        ? request.bottom < viewportTop
        : index < firstLoadedIndex
    )
    .map(({ request, index }) => ({
      id: request.id,
      label: `${index + 1} of ${total}`,
    }));

  const visible = pinned.slice(-STICKY_CAP);
  return { pinned, visible, hiddenCount: pinned.length - visible.length };
}

export interface RailPrompt {
  id: string;
  /** Content-coordinate bounds when rendered in the DOM; omitted while unloaded. */
  top?: number;
  bottom?: number;
}

export interface RailMarker {
  id: string;
  index: number;
  loaded: boolean;
  active: boolean;
  /** Vertical center in px from the top of the rail. */
  y: number;
}

export interface RailLayoutInput {
  prompts: RailPrompt[];
  scrollTop: number;
  viewportHeight: number;
  scrollHeight: number;
  railHeight: number;
}

const MAX_EARLIER_SEGMENT_RATIO = 0.45;
const RAIL_MIN_TICK_GAP = 6;
const RAIL_MIN_SEGMENT_PX = 8;
const EARLIER_GAP_PX = 4;

/**
 * Compute rail marker positions and active state from session prompts and
 * scroller geometry. Unloaded prompts pack evenly into a compact top segment
 * with a minimum 6px tick separation (span capped at 45% of the rail height);
 * loaded prompts map linearly from their content offset. Exactly one loaded
 * prompt is active when any is in the DOM: the intersecting prompt nearest the
 * viewport top, or else the latest loaded prompt above the viewport (falling
 * back to the first loaded prompt).
 */
export function computeRailMarkers({
  prompts,
  scrollTop,
  viewportHeight,
  scrollHeight,
  railHeight,
}: RailLayoutInput): RailMarker[] {
  if (prompts.length === 0) return [];

  const viewportTop = scrollTop;
  const viewportBottom = scrollTop + viewportHeight;

  let activeId: string | null = null;
  let nearestIntersecting: { id: string; dist: number } | null = null;
  let latestAboveId: string | null = null;
  let firstLoadedId: string | null = null;

  for (const p of prompts) {
    if (p.top === undefined || p.bottom === undefined) continue;
    if (firstLoadedId === null) firstLoadedId = p.id;
    if (p.bottom > viewportTop && p.top < viewportBottom) {
      const dist = Math.max(0, p.top - viewportTop);
      if (!nearestIntersecting || dist < nearestIntersecting.dist) {
        nearestIntersecting = { id: p.id, dist };
      }
    } else if (p.bottom <= viewportTop) {
      latestAboveId = p.id;
    }
  }
  activeId = nearestIntersecting?.id ?? latestAboveId ?? firstLoadedId;

  const unloadedCount = prompts.reduce(
    (n, p) => n + (p.top === undefined ? 1 : 0),
    0,
  );
  const safeRailHeight = Math.max(0, railHeight);
  const earlierSpan =
    unloadedCount > 0
      ? Math.min(
          Math.max(RAIL_MIN_SEGMENT_PX, (unloadedCount - 1) * RAIL_MIN_TICK_GAP),
          safeRailHeight * MAX_EARLIER_SEGMENT_RATIO,
        )
      : 0;
  const earlierStep =
    unloadedCount > 1
      ? earlierSpan / (unloadedCount - 1)
      : RAIL_MIN_SEGMENT_PX;
  const earlierOffset = earlierStep / 2;
  const earlierBottom =
    unloadedCount > 0
      ? earlierOffset + (unloadedCount - 1) * earlierStep
      : 0;
  const loadedMinY =
    unloadedCount > 0
      ? Math.min(safeRailHeight, earlierBottom + EARLIER_GAP_PX)
      : 0;

  let unloadedIdx = 0;
  return prompts.map((p, index) => {
    const loaded = p.top !== undefined;
    let y: number;
    if (!loaded) {
      y = earlierOffset + unloadedIdx * earlierStep;
      unloadedIdx += 1;
    } else {
      const rawY = scrollHeight > 0 ? (p.top! / scrollHeight) * safeRailHeight : 0;
      y = Math.max(loadedMinY, Math.min(safeRailHeight, rawY));
    }
    return {
      id: p.id,
      index,
      loaded,
      active: loaded && p.id === activeId,
      y,
    };
  });
}
