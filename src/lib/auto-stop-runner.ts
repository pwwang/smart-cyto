import { InMemoryAgentRunner } from "@copilotkit/runtime/v2";
import type { AgentRunnerRunRequest } from "@copilotkit/runtime/v2";
import type { Observable } from "rxjs";
import type { BaseEvent } from "@ag-ui/client";

/**
 * An InMemoryAgentRunner that auto-stops the previous run when a new run
 * is requested on the same thread.
 *
 * The default InMemoryAgentRunner throws "Thread already running" if a
 * second run() call arrives before the first completes. This runner
 * instead aborts the in-flight run and starts the new one — the user's
 * latest message takes priority over a stale run.
 */
export class AutoStopAgentRunner extends InMemoryAgentRunner {
  override run(request: AgentRunnerRunRequest): Observable<BaseEvent> {
    // If the thread is already running, stop it first so the new run
    // can proceed without hitting the "Thread already running" guard.
    this.stop({ threadId: request.threadId });
    return super.run(request);
  }
}
