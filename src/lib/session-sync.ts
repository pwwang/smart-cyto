/**
 * Pure decisions for reconciling the chat panel with the server.
 *
 * A run can outlive one SSE connection, so the panel polls the session state
 * and, if the stream has gone silent mid-run, forces a reconcile. Keeping the
 * two rules here makes them testable without rendering the page.
 */

/** How often the panel polls the session state. */
export const SYNC_INTERVAL_MS = 15_000;

/** How long a run may go without a client-side update before the stream is
 * presumed dead. */
export const STALE_MS = 120_000;

/** How long an active run may go without an event before the transcript shows
 * a thinking indicator. */
export const QUIET_MS = 1_500;

/**
 * Whether the server's message list should replace the client's.
 *
 * Only a longer server list wins: while a stream is alive the server may lag,
 * and replacing equal-length lists would fight the stream.
 */
export function shouldReplace(clientCount: number, serverCount: number): boolean {
  return serverCount > clientCount;
}

/**
 * Whether a running agent has gone quiet long enough that its stream is
 * probably dead. `running` may itself be stuck true, which is exactly the
 * case this detects.
 */
export function isStale(lastEventAt: number, now: number, running: boolean): boolean {
  return running && now - lastEventAt >= STALE_MS;
}

/**
 * Whether a running agent's stream has gone quiet long enough to show a
 * thinking indicator at the end of the transcript.
 */
export function isQuiet(
  running: boolean,
  now: number,
  lastEventAt: number,
  quietMs = QUIET_MS
): boolean {
  return running && now - lastEventAt >= quietMs;
}
