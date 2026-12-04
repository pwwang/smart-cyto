import { InMemoryAgentRunner } from "@copilotkit/runtime/v2";

/**
 * An InMemoryAgentRunner that supersedes the previous run when a new run is
 * requested on the same thread — the user's latest message takes priority
 * over a stale run.
 *
 * InMemoryAgentRunner's default `onConcurrentRun: "throw"` rejects the second
 * run with "Thread already running". That is not enough for our flow: the
 * runner's `stop()` marks the thread `stopRequested` and only clears it when
 * the aborted run finishes finalizing, so a stop-then-run (or a follow-up
 * message while a long run is still in flight) throws synchronously and the
 * SSE stream ends with no events. The built-in "supersede" option aborts the
 * prior agent and clears the running/stopRequested flags atomically.
 */
export class AutoStopAgentRunner extends InMemoryAgentRunner {
  constructor() {
    super({ onConcurrentRun: "supersede" });
  }
}
