import { describe, expect, it } from "vitest";
import { AutoStopAgentRunner } from "./auto-stop-runner";

const input = (runId: string, threadId = "thread-1") => ({
  threadId,
  runId,
  messages: [{ id: `msg-${runId}`, role: "user", content: "hi" }],
  tools: [],
  context: [],
  forwardedProps: {},
  state: {},
});

/** An agent whose run stays in flight until abortRun() rejects it. */
function gatedAgent() {
  let abort!: (error: Error) => void;
  const never = new Promise<void>((_, reject) => {
    abort = reject;
  });
  return {
    agentId: "default",
    messages: [],
    abortRun: () => abort(new Error("aborted")),
    runAgent: async (_input: unknown, opts: { onEvent: (a: { event: unknown }) => void }) => {
      opts?.onEvent?.({ event: { type: "RUN_STARTED", threadId: "thread-1", runId: "first" } });
      await never;
    },
  };
}

/** An agent that emits a start and a finish, then returns. */
function finishingAgent() {
  return {
    agentId: "default",
    messages: [],
    abortRun: () => {},
    runAgent: async (_input: unknown, opts: { onEvent: (a: { event: unknown }) => void }) => {
      opts?.onEvent?.({ event: { type: "RUN_STARTED", threadId: "thread-1", runId: "second" } });
      opts?.onEvent?.({ event: { type: "RUN_FINISHED", threadId: "thread-1", runId: "second" } });
    },
  };
}

function collect(runner: AutoStopAgentRunner, agent: unknown, runId: string) {
  const events: string[] = [];
  runner
    .run({
      threadId: "thread-1",
      agent: agent as never,
      input: input(runId) as never,
    })
    .subscribe({
      next: (event) => events.push(event.type),
      error: (error) => events.push(`error:${error.message}`),
    });
  return events;
}

describe("AutoStopAgentRunner", () => {
  it("supersedes an in-flight run instead of throwing", async () => {
    const runner = new AutoStopAgentRunner();
    collect(runner, gatedAgent(), "first");
    await new Promise((resolve) => setTimeout(resolve, 20));

    let second: string[] = [];
    expect(() => {
      second = collect(runner, finishingAgent(), "second");
    }).not.toThrow();

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(second).toContain("RUN_STARTED");
    expect(second).toContain("RUN_FINISHED");
  });

  it("starts a new run after the previous one was stopped", async () => {
    const runner = new AutoStopAgentRunner();
    collect(runner, gatedAgent(), "first");
    await new Promise((resolve) => setTimeout(resolve, 20));
    await runner.stop({ threadId: "thread-1" });

    let second: string[] = [];
    expect(() => {
      second = collect(runner, finishingAgent(), "second");
    }).not.toThrow();

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(second).toEqual(["RUN_STARTED", "RUN_FINISHED"]);
  });
});
