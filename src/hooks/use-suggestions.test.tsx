import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, cleanup } from "@testing-library/react";

const useConfigureSuggestionsMock = vi.fn();
let mockSessionId: string | null = "session-1";
let mockAgent: {
  messages?: Array<{ role?: string; content?: string }>;
  state?: Record<string, unknown>;
} = {
  messages: [
    { role: "user", content: "Run QC" },
    { role: "assistant", content: "QC finished with 5,000 cells." },
  ],
  state: { async_tasks: {} },
};

vi.mock("@copilotkit/react-core/v2", () => ({
  useConfigureSuggestions: (...args: unknown[]) =>
    useConfigureSuggestionsMock(...args),
  useAgent: () => ({ agent: mockAgent }),
  UseAgentUpdate: { OnStateChanged: "OnStateChanged" },
}));

vi.mock("./use-session-context", () => ({
  useSessionContext: () => ({ currentSessionId: mockSessionId }),
}));

import { useSuggestions } from "./use-suggestions";

beforeEach(() => {
  useConfigureSuggestionsMock.mockClear();
  mockSessionId = "session-1";
  mockAgent = {
    messages: [
      { role: "user", content: "Run QC" },
      { role: "assistant", content: "QC finished with 5,000 cells." },
    ],
    state: { async_tasks: {} },
  };
});

afterEach(cleanup);

describe("useSuggestions", () => {
  it("registers dynamic suggestions targeting the suggest provider", () => {
    renderHook(() => useSuggestions());

    expect(useConfigureSuggestionsMock).toHaveBeenCalledTimes(1);
    const [config, deps] = useConfigureSuggestionsMock.mock.calls[0];
    expect(config).toMatchObject({
      minSuggestions: 2,
      maxSuggestions: 3,
      available: "after-first-message",
      providerAgentId: "suggest",
      consumerAgentId: "*",
    });
    expect(typeof config.instructions).toBe("string");
    expect(config.instructions).toMatch(/stage/i);
    expect(config.instructions).toMatch(/next/i);
    expect(Array.isArray(deps)).toBe(true);
    expect(deps).toContain("session-1");
  });

  it("re-registers with updated deps when the session id changes", () => {
    const { rerender } = renderHook(() => useSuggestions());
    const [, firstDeps] = useConfigureSuggestionsMock.mock.calls[0];
    expect(firstDeps).toContain("session-1");

    mockSessionId = "session-2";
    rerender();

    expect(useConfigureSuggestionsMock).toHaveBeenCalledTimes(2);
    const [, secondDeps] = useConfigureSuggestionsMock.mock.calls[1];
    expect(secondDeps).toContain("session-2");
    expect(secondDeps).not.toEqual(firstDeps);
  });
});
