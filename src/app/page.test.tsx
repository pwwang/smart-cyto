import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, fireEvent, cleanup } from "@testing-library/react";
import type { ReactNode } from "react";

// Mock hooks & heavy CopilotKit runtime so HomePage renders with the real
// ChatLayout, EmptyChatState, and Spinner.
const mockAgent = {
  messages: [] as Array<Record<string, unknown>>,
  state: {} as Record<string, unknown>,
  isRunning: false,
  setMessages: vi.fn((msgs: Array<Record<string, unknown>>) => {
    mockAgent.messages = msgs;
  }),
  setState: vi.fn((st: Record<string, unknown>) => {
    mockAgent.state = st;
  }),
  subscribe: vi.fn(() => ({ unsubscribe: vi.fn() })),
};

const copilotProps: {
  messageView?: { cursor?: () => ReactNode };
} = {};

let mockSessionCtx = {
  currentSessionId: "sess-1" as string | null,
  isLoading: false,
  sessions: [{ thread_id: "sess-1", name: "Test", created_at: "", updated_at: "" }],
  refreshSessions: vi.fn(),
};

vi.mock("@copilotkit/react-core/v2", () => ({
  UseAgentUpdate: { OnStateChanged: "OnStateChanged" },
  useAgent: () => ({ agent: mockAgent, isReady: true }),
  CopilotChat: ({
    children,
    messageView,
  }: {
    children: (props: {
      messageView: ReactNode;
      input: ReactNode;
      suggestionView: ReactNode;
    }) => ReactNode;
    messageView?: { cursor?: () => ReactNode };
  }) => {
    copilotProps.messageView = messageView;
    return (
      <>
        {children({
          messageView: (
            <div data-testid="rendered-messages">
              {mockAgent.messages.map((m) => (
                <div
                  key={String(m.id)}
                  id={m.id ? String(m.id) : undefined}
                  data-request-id={m.role === "user" ? String(m.id) : undefined}
                >
                  {String(m.content)}
                </div>
              ))}
            </div>
          ),
          input: <input aria-label="composer" />,
          suggestionView: null,
        })}
      </>
    );
  },
}));

vi.mock("@/hooks/use-session-context", () => ({
  useSessionContext: () => mockSessionCtx,
}));

vi.mock("@/hooks", () => ({
  useGenerativeUIExamples: () => {},
  useSuggestions: () => {},
}));

vi.mock("@/hooks/use-ask-user-question", () => ({
  useAskUserQuestion: () => {},
}));

vi.mock("@/hooks/use-propose-plan", () => ({
  useProposePlan: () => {},
}));

vi.mock("@/hooks/use-agent-mode", () => ({
  useAgentMode: () => ({ mode: "agent" as const, setMode: vi.fn() }),
}));

vi.mock("@/components/smart-cyto-layout", () => ({
  SmartCytoLayout: ({
    chatContent,
    sidebarBottom,
  }: {
    chatContent: ReactNode;
    sidebarBottom?: ReactNode;
  }) => (
    <div>
      {chatContent}
      {sidebarBottom}
    </div>
  ),
}));

const monitorProps: {
  onJumpToAnchor?: (anchorId: string) => Promise<boolean>;
} = {};

vi.mock("@/components/subagent-monitor", () => ({
  SubAgentMonitor: (props: {
    threadId?: string | null;
    onJumpToAnchor?: (anchorId: string) => Promise<boolean>;
  }) => {
    monitorProps.onJumpToAnchor = props.onJumpToAnchor;
    return null;
  },
}));

vi.mock("@/components/archived-sessions", () => ({
  ArchivedSessions: () => null,
}));

vi.mock("@/components/session-list", () => ({
  SessionList: () => null,
}));

vi.mock("@/components/artifact-panel", () => ({
  ArtifactPanel: () => null,
}));

vi.mock("@/components/auth/login-gate", () => ({
  LoginGate: () => null,
}));

vi.mock("@/components/auth/account-footer", () => ({
  AccountFooter: () => null,
}));

import HomePage from "./page";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
});

beforeEach(() => {
  mockAgent.messages = [];
  mockAgent.state = {};
  mockAgent.isRunning = false;
  mockAgent.setMessages.mockClear();
  mockAgent.setState.mockClear();
  copilotProps.messageView = undefined;
  mockSessionCtx = {
    currentSessionId: "sess-1",
    isLoading: false,
    sessions: [{ thread_id: "sess-1", name: "Test", created_at: "", updated_at: "" }],
    refreshSessions: vi.fn(),
  };
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("HomePage message loading & pagination", () => {
  it("replaces CopilotKit's streaming cursor with nothing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) =>
        Promise.resolve(
          String(url).includes("/api/auth/me")
            ? jsonResponse({ id: "local", username: "local", role: "user" })
            : jsonResponse({
                messages: [],
                async_tasks: {},
                next_before: null,
                has_more: false,
              })
        )
      )
    );

    render(<HomePage />);

    await waitFor(() => {
      expect(copilotProps.messageView).toBeTruthy();
    });
    const cursor = copilotProps.messageView?.cursor;
    expect(cursor).toBeTypeOf("function");
    expect(cursor?.()).toBeNull();
  });

  it("shows loading indicator and NOT EmptyChatState while session history is still loading", async () => {
    let resolveState!: (res: Response) => void;
    const statePromise = new Promise<Response>((resolve) => {
      resolveState = resolve;
    });

    const fetchMock = vi.fn((url: string) => {
      if (String(url).includes("/api/auth/me")) {
        return Promise.resolve(jsonResponse({ id: "local", username: "local", role: "user" }));
      }
      if (String(url).includes("/api/sessions/sess-1/state")) {
        return statePromise;
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<HomePage />);

    const status = screen.getByRole("status");
    expect(status.getAttribute("aria-live")).toBe("polite");
    expect(status.textContent).toMatch(/Loading messages/i);
    expect(screen.queryByTestId("empty-chat-state")).toBeNull();

    // Now resolve with an empty transcript: EmptyChatState appears and spinner hides
    resolveState(
      jsonResponse({
        messages: [],
        async_tasks: {},
        next_before: null,
        has_more: false,
      })
    );

    await waitFor(() => {
      expect(screen.getByTestId("empty-chat-state")).toBeTruthy();
    });
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows compacted notice and loads earlier page on click", async () => {
    const requestedUrls: string[] = [];
    const fetchMock = vi.fn((url: string) => {
      const s = String(url);
      requestedUrls.push(s);
      if (s.includes("/api/auth/me")) {
        return Promise.resolve(jsonResponse({ id: "local", username: "local", role: "user" }));
      }
      if (s.includes("/api/sessions/sess-1/state") && s.includes("before=m3")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "m1", role: "user", content: "older-1" },
              { id: "m2", role: "assistant", content: "older-2" },
            ],
            async_tasks: {},
            next_before: null,
            has_more: false,
            summarized: true,
          })
        );
      }
      if (s.includes("/api/sessions/sess-1/state")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "m3", role: "user", content: "recent-3" },
              { id: "m4", role: "assistant", content: "recent-4" },
            ],
            async_tasks: {},
            next_before: "m3",
            has_more: true,
            stale: true,
            summarized: true,
          })
        );
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<HomePage />);

    await waitFor(() => {
      expect(
        screen.getByText(
          "Earlier messages were compacted; showing the most recent saved transcript."
        )
      ).toBeTruthy();
    });

    // Initial fetch requested a bounded page (limit=30), not whole history
    expect(
      requestedUrls.some((u) => u.includes("/api/sessions/sess-1/state?limit=30"))
    ).toBe(true);
    expect(mockAgent.messages.map((m) => m.id)).toEqual(["m3", "m4"]);

    const loadBtn = screen.getByRole("button", { name: "Load earlier messages" });
    fireEvent.click(loadBtn);

    await waitFor(() => {
      expect(mockAgent.messages.map((m) => m.id)).toEqual(["m1", "m2", "m3", "m4"]);
    });
    // Button disappears once has_more becomes false
    expect(screen.queryByRole("button", { name: /Load earlier messages/i })).toBeNull();
  });

  it("clicking an unloaded stack row fetches successive before pages, prepends messages, clears busy state, and scrolls target into view", async () => {
    const userIndex = [
      { id: "m1", text: "first prompt" },
      { id: "m3", text: "second prompt" },
      { id: "m5", text: "third prompt" },
    ];
    const requestedUrls: string[] = [];
    const fetchMock = vi.fn((url: string) => {
      const s = String(url);
      requestedUrls.push(s);
      if (s.includes("/api/auth/me")) {
        return Promise.resolve(jsonResponse({ id: "local", username: "local", role: "user" }));
      }
      if (s.includes("/api/sessions/sess-1/state") && s.includes("before=m3")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "m1", role: "user", content: "first prompt" },
              { id: "m2", role: "assistant", content: "reply-1" },
            ],
            user_messages: userIndex,
            async_tasks: {},
            next_before: null,
            has_more: false,
          })
        );
      }
      if (s.includes("/api/sessions/sess-1/state") && s.includes("before=m5")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "m3", role: "user", content: "second prompt" },
              { id: "m4", role: "assistant", content: "reply-2" },
            ],
            user_messages: userIndex,
            async_tasks: {},
            next_before: "m3",
            has_more: true,
          })
        );
      }
      if (s.includes("/api/sessions/sess-1/state")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "m5", role: "user", content: "third prompt" },
              { id: "m6", role: "assistant", content: "reply-3" },
            ],
            user_messages: userIndex,
            async_tasks: {},
            next_before: "m5",
            has_more: true,
          })
        );
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    const origGetRect = HTMLElement.prototype.getBoundingClientRect;
    const rectSpy = vi
      .spyOn(HTMLElement.prototype, "getBoundingClientRect")
      .mockImplementation(function (this: HTMLElement) {
        if (this.className.includes("overflow-y-auto")) {
          return { top: 20, bottom: 520, height: 500, left: 0, right: 600, width: 600, x: 0, y: 20, toJSON: () => ({}) } as DOMRect;
        }
        if (this.dataset?.requestId === "m1") {
          return { top: 220, bottom: 260, height: 40, left: 0, right: 600, width: 600, x: 0, y: 220, toJSON: () => ({}) } as DOMRect;
        }
        if (this.dataset?.requestId) {
          return { top: 300, bottom: 340, height: 40, left: 0, right: 600, width: 600, x: 0, y: 300, toJSON: () => ({}) } as DOMRect;
        }
        return origGetRect.call(this);
      });

    try {
      const { container } = render(<HomePage />);

      // All 3 session prompts should appear on the rail (m1 and m3 unloaded, m5 loaded)
      await waitFor(() => {
        expect(screen.getAllByTestId("prompt-rail-marker")).toHaveLength(3);
      });
      const markers = screen.getAllByTestId("prompt-rail-marker");
      expect(markers.map((m) => m.dataset.loaded)).toEqual(["false", "false", "true"]);

      // Click the unloaded marker for m1
      fireEvent.click(markers[0]);

      await waitFor(() => {
        expect(mockAgent.messages.map((m) => m.id)).toEqual([
          "m1",
          "m2",
          "m3",
          "m4",
          "m5",
          "m6",
        ]);
      });

      // Fetched successive `before` pages in order
      const stateUrls = requestedUrls.filter((u) => u.includes("/api/sessions/sess-1/state"));
      expect(stateUrls.some((u) => u.includes("before=m5"))).toBe(true);
      expect(stateUrls.some((u) => u.includes("before=m3"))).toBe(true);
      expect(mockAgent.setMessages).toHaveBeenCalled();

      // jumpTargetId cleared (no loading status or aria-busy) and target scrolled into view
      await waitFor(() => {
        expect(screen.queryByRole("status")).toBeNull();
        expect(container.querySelector('[aria-busy="true"]')).toBeNull();
        const scroller = container.querySelector(".overflow-y-auto") as HTMLDivElement;
        // offset = m1.top (220) - scroller.top (20) + scrollTop (0) = 200; minus 8 = 192
        expect(scroller.scrollTop).toBe(192);
      });
    } finally {
      rectSpy.mockRestore();
    }
  });

  it("queues a jump click that arrives while another load is in flight", async () => {
    const userIndex = [
      { id: "m1", text: "first prompt" },
      { id: "m3", text: "second prompt" },
      { id: "m5", text: "third prompt" },
    ];
    let resolvePage2!: (res: Response) => void;
    const page2Promise = new Promise<Response>((resolve) => {
      resolvePage2 = resolve;
    });

    const fetchMock = vi.fn((url: string) => {
      const s = String(url);
      if (s.includes("/api/auth/me")) {
        return Promise.resolve(jsonResponse({ id: "local", username: "local", role: "user" }));
      }
      if (s.includes("/api/sessions/sess-1/state") && s.includes("before=m5")) {
        return page2Promise;
      }
      if (s.includes("/api/sessions/sess-1/state") && s.includes("before=m3")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "m1", role: "user", content: "first prompt" },
              { id: "m2", role: "assistant", content: "reply-1" },
            ],
            user_messages: userIndex,
            async_tasks: {},
            next_before: null,
            has_more: false,
          })
        );
      }
      if (s.includes("/api/sessions/sess-1/state")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "m5", role: "user", content: "third prompt" },
              { id: "m6", role: "assistant", content: "reply-3" },
            ],
            user_messages: userIndex,
            async_tasks: {},
            next_before: "m5",
            has_more: true,
          })
        );
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<HomePage />);

    await waitFor(() => {
      expect(screen.getAllByTestId("prompt-rail-marker")).toHaveLength(3);
    });

    // Start a regular load-earlier fetch (remains in flight)
    fireEvent.click(screen.getByRole("button", { name: "Load earlier messages" }));

    // While in flight, click the unloaded m1 marker -> must queue, not drop
    fireEvent.click(screen.getAllByTestId("prompt-rail-marker")[0]);

    // Finish the in-flight page 2 fetch; queued jump should now fetch page 3 (before=m3)
    resolvePage2(
      jsonResponse({
        messages: [
          { id: "m3", role: "user", content: "second prompt" },
          { id: "m4", role: "assistant", content: "reply-2" },
        ],
        user_messages: userIndex,
        async_tasks: {},
        next_before: "m3",
        has_more: true,
      })
    );

    await waitFor(() => {
      expect(mockAgent.messages.map((m) => m.id)).toEqual([
        "m1",
        "m2",
        "m3",
        "m4",
        "m5",
        "m6",
      ]);
    });
  });

  it("jumpToAnchor pages back until the anchor element exists, then scrolls it", async () => {
    const requestedUrls: string[] = [];
    const fetchMock = vi.fn((url: string) => {
      const s = String(url);
      requestedUrls.push(s);
      if (s.includes("/api/auth/me")) {
        return Promise.resolve(jsonResponse({ id: "local", username: "local", role: "user" }));
      }
      // Going further back exposes the subagent tool row's DOM anchor.
      if (s.includes("/api/sessions/sess-1/state") && s.includes("before=m5")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "subagent-thread-9", role: "tool", content: "anchor row" },
            ],
            async_tasks: {},
            next_before: null,
            has_more: false,
          })
        );
      }
      if (s.includes("/api/sessions/sess-1/state")) {
        return Promise.resolve(
          jsonResponse({
            messages: [
              { id: "m5", role: "user", content: "third prompt" },
              { id: "m6", role: "assistant", content: "reply-3" },
            ],
            async_tasks: {},
            next_before: "m5",
            has_more: true,
          })
        );
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<HomePage />);

    await waitFor(() => expect(screen.getByText("third prompt")).toBeTruthy());
    await waitFor(() => expect(monitorProps.onJumpToAnchor).toBeTruthy());

    // The newest page does not contain the anchor: the jump must page for it.
    expect(document.getElementById("subagent-thread-9")).toBeNull();

    const jump = monitorProps.onJumpToAnchor!;
    // Not wrapped in act(): React defers the committed page until act exits,
    // while the real jump re-checks the DOM between animation frames.
    const found = await jump("subagent-thread-9");

    expect(found).toBe(true);
    expect(document.getElementById("subagent-thread-9")).toBeTruthy();
    expect(
      requestedUrls.some((u) => u.includes("before=m5"))
    ).toBe(true);
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({
      behavior: "smooth",
      block: "center",
    });
  });
});
