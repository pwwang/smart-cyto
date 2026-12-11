import { describe, it, expect, vi, afterEach } from "vitest";
import {
  render,
  screen,
  fireEvent,
  waitFor,
  cleanup,
} from "@testing-library/react";
import { SessionPopup } from "./session-popup";
import { useSessionContext } from "@/hooks/use-session-context";

vi.mock("@/hooks/use-session-context", () => ({
  useSessionContext: vi.fn(),
}));

function session(id: string, name: string) {
  return {
    thread_id: id,
    name,
    created_at: "2026-08-01T00:00:00Z",
    updated_at: "2026-08-02T00:00:00Z",
    has_files: true,
  };
}

function mockContext(overrides: Record<string, unknown> = {}) {
  vi.mocked(useSessionContext).mockReturnValue({
    sessions: [session("t0", "Alpha"), session("t1", "Beta")],
    currentSessionId: null,
    isLoading: false,
    error: null,
    createSession: vi.fn(),
    switchSession: vi.fn(),
    deleteSession: vi.fn(),
    renameSession: vi.fn(),
    refreshSessions: vi.fn(),
    hasMoreSessions: false,
    loadMoreSessions: vi.fn(),
    archivedSessions: [],
    archiveSession: vi.fn(),
    unarchiveSession: vi.fn(),
    loadArchivedSessions: vi.fn(),
    ...overrides,
  } as unknown as ReturnType<typeof useSessionContext>);
}

afterEach(() => {
  cleanup();
  vi.mocked(useSessionContext).mockReset();
});

describe("SessionPopup", () => {
  it("loads further pages on open and dedupes by thread_id", async () => {
    const loadMoreSessions = vi
      .fn()
      .mockResolvedValueOnce({
        // "Beta" duplicates a preloaded row; only the new "Gamma" is added.
        page: [session("t1", "Beta"), session("t2", "Gamma")],
        hasMore: true,
      })
      .mockResolvedValueOnce({ page: [session("t3", "Delta")], hasMore: false });
    mockContext({ hasMoreSessions: true, loadMoreSessions });

    render(<SessionPopup onClose={vi.fn()} />);

    await screen.findByText("Delta");

    expect(loadMoreSessions).toHaveBeenCalledTimes(2);
    expect(loadMoreSessions).toHaveBeenNthCalledWith(1, 50);
    expect(loadMoreSessions).toHaveBeenNthCalledWith(2, 52);
    expect(screen.getByText("Alpha")).toBeTruthy();
    expect(screen.getAllByText("Beta")).toHaveLength(1);
    expect(screen.getByText("Gamma")).toBeTruthy();
    expect(screen.getByText("Delta")).toBeTruthy();
  });

  it("shows Loading more sessions… while fetching", async () => {
    let resolveLoad!: (value: unknown) => void;
    const loadMoreSessions = vi.fn().mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveLoad = resolve;
        })
    );
    mockContext({ hasMoreSessions: true, loadMoreSessions });

    render(<SessionPopup onClose={vi.fn()} />);

    expect(await screen.findByText("Loading more sessions…")).toBeTruthy();

    resolveLoad({ page: [], hasMore: false });
    await waitFor(() =>
      expect(screen.queryByText("Loading more sessions…")).toBeNull()
    );
  });

  it("states that more remain unloaded when loading cannot finish", async () => {
    const loadMoreSessions = vi.fn().mockRejectedValue(new Error("boom"));
    mockContext({ hasMoreSessions: true, loadMoreSessions });

    render(<SessionPopup onClose={vi.fn()} />);

    expect(await screen.findByText(/unloaded/i)).toBeTruthy();
  });

  it("filters loaded rows by search", () => {
    mockContext();
    render(<SessionPopup onClose={vi.fn()} />);

    fireEvent.change(screen.getByPlaceholderText("Search sessions..."), {
      target: { value: "Alph" },
    });

    expect(screen.getByText("Alpha")).toBeTruthy();
    expect(screen.queryByText("Beta")).toBeNull();
  });
});
