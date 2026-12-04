/** Keep a dragged sidebar width inside its allowed range. */
export function clampWidth(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

// Sub-pixel layout maths makes exact equality unreliable: a list scrolled to
// the bottom can leave 0.4px of "remaining" travel.
const EPSILON = 1;

/**
 * Whether the scrollable list has content below the fold. The "More ..."
 * affordance is hidden once the list is scrolled to (or past) the bottom.
 */
export function shouldShowMore(
  clientHeight: number,
  scrollHeight: number,
  scrollTop: number
): boolean {
  const hasOverflow = scrollHeight - clientHeight > EPSILON;
  const atBottom = scrollHeight - scrollTop - clientHeight <= EPSILON;
  return hasOverflow && !atBottom;
}
