import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QUIET_MS } from "@/lib/session-sync";
import { useAgentQuiet } from "./use-agent-quiet";

type HandlerName =
  | "onEvent"
  | "onMessagesChanged"
  | "onStateChanged"
  | "onRunInitialized"
  | "onRunFinalized";

function fakeAgent(initialRunning = false) {
  let running = initialRunning;
  let handlers: Partial<Record<HandlerName, () => void>> = {};
  const unsubscribe = vi.fn();
  const agent = {
    get isRunning() {
      return running;
    },
    subscribe: vi.fn((next: Partial<Record<HandlerName, () => void>>) => {
      handlers = next;
      return { unsubscribe };
    }),
  };
  return {
    agent,
    subscribe: agent.subscribe,
    unsubscribe,
    setRunning(value: boolean) {
      running = value;
    },
    emit(name: HandlerName) {
      handlers[name]?.();
    },
  };
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("useAgentQuiet", () => {
  it("stays false while events keep arriving, even with a run active", () => {
    vi.useFakeTimers();
    const harness = fakeAgent(true);
    const { result } = renderHook(() =>
      useAgentQuiet(harness.agent, true, "sess-1"),
    );

    act(() => {
      vi.advanceTimersByTime(QUIET_MS - 200);
    });
    expect(result.current.quiet).toBe(false);

    for (const event of [
      "onEvent",
      "onMessagesChanged",
      "onStateChanged",
      "onRunInitialized",
    ] as const) {
      act(() => harness.emit(event));
      act(() => {
        vi.advanceTimersByTime(QUIET_MS - 200);
      });
      expect(result.current.quiet).toBe(false);
    }
  });

  it("turns true after QUIET_MS of silence while a run is active", () => {
    vi.useFakeTimers();
    const harness = fakeAgent(true);
    const { result } = renderHook(() =>
      useAgentQuiet(harness.agent, true, "sess-1"),
    );

    expect(result.current.quiet).toBe(false);
    act(() => {
      vi.advanceTimersByTime(QUIET_MS - 1);
    });
    expect(result.current.quiet).toBe(false);

    // One poll tick later the quiet window has passed.
    act(() => {
      vi.advanceTimersByTime(QUIET_MS);
    });
    expect(result.current.quiet).toBe(true);
  });

  it("returns to false as soon as an event arrives", () => {
    vi.useFakeTimers();
    const harness = fakeAgent(true);
    const { result } = renderHook(() =>
      useAgentQuiet(harness.agent, true, "sess-1"),
    );

    act(() => {
      vi.advanceTimersByTime(QUIET_MS);
    });
    expect(result.current.quiet).toBe(true);

    act(() => harness.emit("onEvent"));
    expect(result.current.quiet).toBe(false);
  });

  it("returns to false when the run ends", () => {
    vi.useFakeTimers();
    const harness = fakeAgent(true);
    const { result } = renderHook(() =>
      useAgentQuiet(harness.agent, true, "sess-1"),
    );

    act(() => {
      vi.advanceTimersByTime(QUIET_MS);
    });
    expect(result.current.quiet).toBe(true);

    act(() => harness.setRunning(false));
    act(() => {
      vi.advanceTimersByTime(250);
    });
    expect(result.current.quiet).toBe(false);
  });

  it("starts a new session false with a fresh event clock", () => {
    vi.useFakeTimers();
    const harness = fakeAgent(true);
    const { result, rerender } = renderHook(
      ({ sessionId }) => useAgentQuiet(harness.agent, true, sessionId),
      { initialProps: { sessionId: "sess-1" } },
    );

    act(() => {
      vi.advanceTimersByTime(QUIET_MS);
    });
    expect(result.current.quiet).toBe(true);

    rerender({ sessionId: "sess-2" });
    expect(result.current.quiet).toBe(false);

    act(() => {
      vi.advanceTimersByTime(QUIET_MS - 1);
    });
    expect(result.current.quiet).toBe(false);
    act(() => {
      vi.advanceTimersByTime(250);
    });
    expect(result.current.quiet).toBe(true);
  });

  it("unsubscribes on unmount", () => {
    vi.useFakeTimers();
    const harness = fakeAgent(true);
    const { unmount } = renderHook(() =>
      useAgentQuiet(harness.agent, true, "sess-1"),
    );
    unmount();
    expect(harness.unsubscribe).toHaveBeenCalledTimes(1);
  });
});
