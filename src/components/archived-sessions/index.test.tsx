import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { ArchivedSessions } from "./index";
import { useSessionContext } from "@/hooks/use-session-context";

vi.mock("@/hooks/use-session-context", () => ({
  useSessionContext: vi.fn(),
}));

const ARCHIVED = {
  thread_id: "t-arch",
  name: "Old analysis",
  created_at: "2026-07-01T00:00:00Z",
  updated_at: "2026-07-02T00:00:00Z",
  has_files: true,
  archived: true,
};

function mockContext(overrides: Record<string, unknown> = {}) {
  vi.mocked(useSessionContext).mockReturnValue({
    sessions: [],
    archivedSessions: [],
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

describe("ArchivedSessions", () => {
  it("renders nothing when no sessions are archived", () => {
    mockContext({ archivedSessions: [] });
    render(<ArchivedSessions />);

    expect(screen.queryByTestId("archived-toggle")).toBeNull();
  });

  it("shows the archived count collapsed by default", () => {
    mockContext({ archivedSessions: [ARCHIVED] });
    render(<ArchivedSessions />);

    const toggle = screen.getByTestId("archived-toggle");
    expect(toggle.textContent).toContain("Archived");
    expect(toggle.textContent).toContain("1 total");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    // Collapsed: the archived row is not in the DOM at all.
    expect(screen.queryByText("Old analysis")).toBeNull();
  });

  it("loads once on expand and lists the archived rows", () => {
    const loadArchivedSessions = vi.fn();
    mockContext({ archivedSessions: [ARCHIVED], loadArchivedSessions });
    render(<ArchivedSessions />);

    fireEvent.click(screen.getByTestId("archived-toggle"));

    expect(loadArchivedSessions).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Old analysis")).toBeTruthy();
    expect(
      screen.getByTestId("archived-toggle").getAttribute("aria-expanded")
    ).toBe("true");
  });

  it("unarchives a row from its menu", () => {
    const unarchiveSession = vi.fn();
    mockContext({ archivedSessions: [ARCHIVED], unarchiveSession });
    render(<ArchivedSessions />);

    fireEvent.click(screen.getByTestId("archived-toggle"));
    fireEvent.click(screen.getByTestId("session-menu"));
    fireEvent.click(screen.getByText("Unarchive"));

    expect(unarchiveSession).toHaveBeenCalledWith("t-arch");
  });

  it("gives archived rows the same gutters and rhythm as the active list", () => {
    mockContext({ archivedSessions: [ARCHIVED] });
    render(<ArchivedSessions />);

    fireEvent.click(screen.getByTestId("archived-toggle"));
    const wrapper = screen.getByTestId("archived-rows");

    expect(wrapper.className).toContain("px-2");
    expect(wrapper.className).toContain("space-y-0.5");
    expect(wrapper.contains(screen.getByText("Old analysis"))).toBe(true);
  });
});
