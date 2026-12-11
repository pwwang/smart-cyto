/** Keep a dragged sidebar width inside its allowed range. */
export function clampWidth(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}
