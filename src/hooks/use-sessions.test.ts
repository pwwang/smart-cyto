import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act, waitFor, cleanup } from "@testing-library/react";
import { useSessions, type SessionData } from "./use-sessions";

function session(overrides: Partial<SessionData>): SessionData {
  return {
    thread_id: "t1",
    name: null,
    created_at: "2026-08-01T00:00:00Z",
    updated_at: "2026-08-01T00:00:00Z",
    ...overrides,
  };
}

const NON_EMPTY = session({ thread_id: "t-used", updated_at: "2026-08-02T00:00:00Z" });
const EMPTY = session({ thread_id: "t-empty" });

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  localStorage.clear();
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

function respond(data: unknown, ok = true) {
  return { ok, json: async () => data } as unknown as Response;
}

describe("useSessions", () => {
  it("loads sessions and selects the most recent non-empty one", async () => {
    fetchMock.mockResolvedValue(respond([EMPTY, NON_EMPTY]));

    const { result } = renderHook(() => useSessions());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.sessions).toEqual([NON_EMPTY]);
    expect(result.current.currentSessionId).toBe("t-used");
    expect(result.current.error).toBeNull();
  });

  it("filters empty threads but preserves the current session on refresh", async () => {
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));

    const { result } = renderHook(() => useSessions());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    // Switch to an empty thread (e.g. a freshly created one), then refresh.
    await act(async () => result.current.switchSession("t-empty"));
    fetchMock.mockResolvedValue(
      respond([
        session({
          thread_id: "t-empty",
          created_at: "2026-08-03T00:00:00Z",
          updated_at: "2026-08-03T00:00:00Z",
        }),
        session({
          thread_id: "t-other-empty",
          created_at: "2026-08-03T00:00:00Z",
          updated_at: "2026-08-03T00:00:00Z",
        }),
        NON_EMPTY,
      ])
    );
    await act(async () => result.current.refreshSessions());

    const ids = result.current.sessions.map((s) => s.thread_id);
    expect(ids).toContain("t-empty"); // current session kept even though empty
    expect(ids).not.toContain("t-other-empty"); // other empty threads dropped
  });

  it("keeps a threadless session with artifacts but does not auto-select it", async () => {
    // Newest row, and the one the app would otherwise land on — but its
    // transcript cannot be loaded, so a threaded session wins the selection.
    const artifactsOnly = session({
      thread_id: "t-artifacts-only",
      created_at: "2026-08-05T00:00:00Z",
      updated_at: "2026-08-05T00:00:00Z",
      thread_exists: false,
      has_files: true,
    });
    fetchMock.mockResolvedValue(respond([artifactsOnly, NON_EMPTY]));

    const { result } = renderHook(() => useSessions());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.sessions.map((s) => s.thread_id)).toEqual([
      "t-artifacts-only",
      "t-used",
    ]);
    expect(result.current.currentSessionId).toBe("t-used");
  });

  it("falls back to the newest visible session when none has a thread", async () => {
    const artifactsOnly = session({
      thread_id: "t-artifacts-only",
      created_at: "2026-08-05T00:00:00Z",
      updated_at: "2026-08-05T00:00:00Z",
      thread_exists: false,
      has_files: true,
    });
    fetchMock.mockResolvedValue(respond([artifactsOnly]));

    const { result } = renderHook(() => useSessions());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.currentSessionId).toBe("t-artifacts-only");
  });

  it("drops a session with no thread and no files unless it is current", async () => {
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));
    const { result } = renderHook(() => useSessions());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    // Timestamps differ, so only the missing thread marks this one dead.
    const gone = session({
      thread_id: "t-gone",
      created_at: "2026-08-06T00:00:00Z",
      updated_at: "2026-08-07T00:00:00Z",
      thread_exists: false,
      has_files: false,
    });
    fetchMock.mockResolvedValue(respond([gone, NON_EMPTY]));
    await act(async () => result.current.refreshSessions());
    expect(result.current.sessions.map((s) => s.thread_id)).not.toContain(
      "t-gone"
    );

    // Selecting it (e.g. to view its artifacts) keeps the row in the list.
    await act(async () => result.current.switchSession("t-gone"));
    await act(async () => result.current.refreshSessions());
    expect(result.current.sessions.map((s) => s.thread_id)).toContain("t-gone");
  });

  it("reuses the latest empty session on create instead of POSTing", async () => {
    const empty = session({
      thread_id: "t-empty",
      created_at: "2026-08-03T00:00:00Z",
      updated_at: "2026-08-03T00:00:00Z",
    });
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));
    const { result } = renderHook(() => useSessions());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    fetchMock.mockResolvedValue(respond([empty, NON_EMPTY]));
    let createdId = "";
    await act(async () => {
      createdId = await result.current.createSession();
    });

    expect(createdId).toBe("t-empty");
    // Mount fetch + reuse check only — no POST.
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls.some(([url, init]) =>
      url === "/api/sessions" && init?.method === "POST"
    )).toBe(false);
    expect(result.current.currentSessionId).toBe("t-empty");
    const reused = result.current.sessions.find((s) => s.thread_id === "t-empty");
    // updated_at bumped client-side so the sidebar shows "just now"
    expect(reused?.updated_at).not.toBe(empty.updated_at);
  });

  it("POSTs a new session when no empty session exists", async () => {
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));
    const { result } = renderHook(() => useSessions());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    const created = session({
      thread_id: "t-new",
      created_at: "2026-08-04T00:00:00Z",
      updated_at: "2026-08-04T00:00:00Z",
    });
    fetchMock
      .mockResolvedValueOnce(respond([NON_EMPTY])) // reuse check
      .mockResolvedValueOnce(respond(created)); // POST

    let createdId = "";
    await act(async () => {
      createdId = await result.current.createSession();
    });

    expect(createdId).toBe("t-new");
    expect(fetchMock.mock.calls.some(([url, init]) =>
      url === "/api/sessions" && init?.method === "POST"
    )).toBe(true);
    expect(result.current.sessions[0].thread_id).toBe("t-new");
  });

  it("deletes a session and switches to the next one", async () => {
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));
    const { result } = renderHook(() => useSessions());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    // Add a second session via the POST path so the list has two.
    fetchMock
      .mockResolvedValueOnce(respond([NON_EMPTY])) // reuse check (no empty)
      .mockResolvedValueOnce(
        respond(session({ thread_id: "t-second", created_at: "2026-08-04T00:00:00Z" }))
      );
    await act(async () => result.current.createSession());
    expect(result.current.currentSessionId).toBe("t-second");

    fetchMock.mockResolvedValue(respond({}));
    await act(async () => result.current.deleteSession("t-second"));

    expect(result.current.sessions).toEqual([NON_EMPTY]);
    expect(result.current.currentSessionId).toBe("t-used");
    expect(fetchMock.mock.calls.some(([url, init]) =>
      url === "/api/sessions/t-second" && init?.method === "DELETE"
    )).toBe(true);
  });

  it("clears the current session when the last one is deleted", async () => {
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));
    const { result } = renderHook(() => useSessions());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    fetchMock.mockResolvedValue(respond({}));
    await act(async () => result.current.deleteSession("t-used"));

    expect(result.current.sessions).toEqual([]);
    expect(result.current.currentSessionId).toBeNull();
  });

  it("renames a session via PATCH and updates the list", async () => {
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));
    const { result } = renderHook(() => useSessions());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    fetchMock.mockResolvedValue(respond({}));
    await act(async () => result.current.renameSession("t-used", "My analysis"));

    expect(result.current.sessions[0].name).toBe("My analysis");
    expect(fetchMock.mock.calls.some(([url, init]) =>
      url === "/api/sessions/t-used" && init?.method === "PATCH"
    )).toBe(true);
  });

  it("sets an error when the initial fetch fails", async () => {
    fetchMock.mockResolvedValue(respond([], false));

    const { result } = renderHook(() => useSessions());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.error).toBe("Failed to fetch sessions");
    expect(result.current.sessions).toEqual([]);
  });

  it("restores the persisted session on mount", async () => {
    localStorage.setItem("smart-cyto:current-session", "t-old");
    const old = session({
      thread_id: "t-old",
      updated_at: "2026-08-02T00:00:00Z",
      name: "Old analysis",
    });
    fetchMock.mockResolvedValue(respond([NON_EMPTY, old]));

    const { result } = renderHook(() => useSessions());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.currentSessionId).toBe("t-old");
  });

  it("falls back to the most recent non-empty session when the persisted one is gone", async () => {
    localStorage.setItem("smart-cyto:current-session", "t-gone");
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));

    const { result } = renderHook(() => useSessions());

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.currentSessionId).toBe("t-used");
  });

  it("persists the selection when switching sessions", async () => {
    fetchMock.mockResolvedValue(respond([NON_EMPTY]));
    const { result } = renderHook(() => useSessions());
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    act(() => result.current.switchSession("t-other"));

    expect(localStorage.getItem("smart-cyto:current-session")).toBe("t-other");
  });
});
