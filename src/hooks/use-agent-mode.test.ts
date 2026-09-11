import { cleanup, renderHook, act } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MODE_STORAGE_KEY, useAgentMode } from "./use-agent-mode";

function fakeAgent(state: Record<string, unknown> = {}) {
  const setState = vi.fn();
  return { agent: { state, setState } as never, setState };
}

describe("useAgentMode", () => {
  beforeEach(() => localStorage.clear());
  // No auto-cleanup in this repo (no vitest globals/setup file), so unmount
  // explicitly rather than leaving a hook mounted for the next case.
  afterEach(cleanup);

  it("defaults to Agent and writes it to the agent", () => {
    const { agent, setState } = fakeAgent({ async_tasks: [] });
    const { result } = renderHook(() => useAgentMode(agent));
    expect(result.current.mode).toBe("agent");
    expect(setState).toHaveBeenCalledWith(expect.objectContaining({ mode: "agent", async_tasks: [] }));
  });

  it("remembers the choice across mounts", () => {
    localStorage.setItem(MODE_STORAGE_KEY, "ask");
    const { agent } = fakeAgent({});
    const { result } = renderHook(() => useAgentMode(agent));
    expect(result.current.mode).toBe("ask");
  });

  it("persists and mirrors a change", () => {
    const { agent, setState } = fakeAgent({});
    const { result } = renderHook(() => useAgentMode(agent));
    act(() => result.current.setMode("plan"));
    expect(result.current.mode).toBe("plan");
    expect(localStorage.getItem(MODE_STORAGE_KEY)).toBe("plan");
    expect(setState).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "plan" }));
  });

  it("falls back to Agent when the stored value is junk", () => {
    localStorage.setItem(MODE_STORAGE_KEY, "nonsense");
    const { agent } = fakeAgent({});
    const { result } = renderHook(() => useAgentMode(agent));
    expect(result.current.mode).toBe("agent");
  });
});
