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
