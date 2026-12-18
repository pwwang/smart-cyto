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

  it("follows a mode written by another writer, such as the settings dialog", () => {
    const { agent, setState } = fakeAgent({});
    const { result } = renderHook(() => useAgentMode(agent));

    act(() => {
      localStorage.setItem(MODE_STORAGE_KEY, "ask");
      window.dispatchEvent(
        new CustomEvent("smart-cyto:preference-change", { detail: MODE_STORAGE_KEY })
      );
    });

    expect(result.current.mode).toBe("ask");
    expect(setState).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "ask" }));
  });
});

describe("the Plan-mode escape hatch", () => {
  beforeEach(() => localStorage.clear());
  afterEach(cleanup);

  // The live state carries LangChain-shaped messages: `type: "human"`, no `role`.
  // Feeding the hook the shape the app really produces is what the first version
  // lacked (its predicate matched nothing, so the hatch silently never fired).
  it("flips out of Plan when the newest human message starts with a run verb", () => {
    localStorage.setItem(MODE_STORAGE_KEY, "plan");
    const { agent, setState } = fakeAgent({
      mode: "plan",
      messages: [{ id: "h1", type: "human", content: "run it" }],
    });
    const { result } = renderHook(() => useAgentMode(agent));
    expect(result.current.mode).toBe("agent");
    expect(localStorage.getItem(MODE_STORAGE_KEY)).toBe("agent");
    expect(setState).toHaveBeenLastCalledWith(expect.objectContaining({ mode: "agent" }));
  });

  it("keeps Plan when the run verb is not the first word", () => {
    localStorage.setItem(MODE_STORAGE_KEY, "plan");
    const { agent } = fakeAgent({ mode: "plan", messages: [{ id: "h2", type: "human", content: "can you run it?" }] });
    const { result } = renderHook(() => useAgentMode(agent));
    expect(result.current.mode).toBe("plan");
  });

  it("still reads the older `role: \"user\"` shape", () => {
    localStorage.setItem(MODE_STORAGE_KEY, "plan");
    const { agent } = fakeAgent({ mode: "plan", messages: [{ id: "h3", role: "user", content: "go ahead" }] });
    const { result } = renderHook(() => useAgentMode(agent));
    expect(result.current.mode).toBe("agent");
  });
});
