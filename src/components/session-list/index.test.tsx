import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, within, waitFor, act } from "@testing-library/react";
import { SessionList } from "./index";
import { useSessionContext } from "@/hooks/use-session-context";

vi.mock("@/hooks/use-session-context", () => ({
  useSessionContext: vi.fn(),
}));

vi.mock("./session-popup", () => ({
  SessionPopup: () => <div data-testid="session-popup" />,
}));

function makeSessions(n: number) {
  return Array.from({ length: n }, (_, i) => ({
    thread_id: `t${i}`,
    name: `Session ${i}`,
    created_at: "2026-08-01T00:00:00Z",
    updated_at: "2026-08-02T00:00:00Z",
    has_files: true,
  }));
}

function mockContext(overrides: Record<string, unknown> = {}) {
  vi.mocked(useSessionContext).mockReturnValue({
    sessions: makeSessions(30),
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
  vi.unstubAllGlobals();
});

/** The rows container — the first row's parent. */
function getList(): HTMLElement {
  const row = screen.getByText("Session 0").closest(".group") as HTMLElement;
  return row.parentElement as HTMLElement;
}

/** Stub the list element's box so the clipping measurement sees overflow. */
function clipList(list: HTMLElement) {
  Object.defineProperty(list, "scrollHeight", {
    configurable: true,
    value: 900,
  });
  Object.defineProperty(list, "clientHeight", {
    configurable: true,
    value: 400,
  });
}

/** Render a list whose clipping measurement reports overflow. */
function renderClipped(overrides: Record<string, unknown> = {}) {
  mockContext({ sessions: makeSessions(5), ...overrides });
  const result = render(<SessionList />);
  clipList(getList());
  // The list re-measures whenever the sessions change, so drive both.
  mockContext({ sessions: makeSessions(5), ...overrides });
  result.rerender(<SessionList />);
  return result;
}

describe("SessionList", () => {
  it("renders up to 30 sessions, not just 10", () => {
    // The hook keeps 30 rows from the 31-row preload page (the 31st row is
    // the continuation probe); the list renders whatever the context holds.
    mockContext();
    render(<SessionList />);

    expect(screen.getAllByText(/^Session \d+$/)).toHaveLength(30);
  });

  it("clips the rows instead of scrolling them", () => {
    mockContext({ sessions: makeSessions(5) });
    render(<SessionList />);

    const list = getList();
    expect(list.className).toContain("overflow-hidden");
    expect(list.className).not.toContain("overflow-y-auto");
  });

  it("renders no More button when nothing is clipped and the server has nothing further", () => {
    mockContext({ sessions: makeSessions(5) });
    render(<SessionList />);

    expect(screen.queryByText(/more/i)).toBeNull();
  });

  it("hides the More pill when the server has more sessions but nothing overflows", () => {
    mockContext({ sessions: makeSessions(5), hasMoreSessions: true });
    render(<SessionList />);

    expect(screen.queryByTestId("more-sticky")).toBeNull();
  });

  it("opens the popup from the More pill when the list is clipped", () => {
    renderClipped({ hasMoreSessions: true });

    fireEvent.click(screen.getByText(/more/i));

    expect(screen.getByTestId("session-popup")).toBeTruthy();
  });

  it("shows the More button and opens the popup when the list is clipped", () => {
    renderClipped();
    expect(screen.getByTestId("more-sticky")).toBeTruthy();

    fireEvent.click(screen.getByText(/more/i));

    expect(screen.getByTestId("session-popup")).toBeTruthy();
    expect(screen.getByTestId("more-sticky")).toBeTruthy();
  });

  it("pins the More control without making it sticky", () => {
    renderClipped();

    const wrapper = screen.getByTestId("more-sticky");
    expect(wrapper.className).not.toContain("sticky");
    expect(wrapper.className).toContain("shrink-0");
    // The button lives inside the pinned wrapper, not loose in the flow.
    expect(wrapper.contains(screen.getByText(/more/i))).toBe(true);
  });

  it("renders the More control as a compact pill", () => {
    renderClipped();

    const label = screen.getByText("More");
    const pill = label.closest("button") as HTMLElement;
    expect(pill).toBeTruthy();
    expect(pill.className).toContain("mx-auto");
    expect(pill.className).toContain("rounded-full");
    expect(pill.querySelector("svg")).toBeTruthy();
  });
});

function openMenu(index = 0) {
  fireEvent.click(screen.getAllByTestId("session-menu")[index]);
}

describe("SessionList row actions", () => {
  it("offers no one-click delete button on the row", () => {
    const deleteSession = vi.fn();
    mockContext({ sessions: makeSessions(2), deleteSession });
    render(<SessionList />);

    // Deletion lives only in the ⋯ menu now — no hover X on the row.
    expect(screen.queryByTitle("Delete session")).toBeNull();
    expect(screen.queryByLabelText("Delete session")).toBeNull();

    openMenu(0);
    fireEvent.click(screen.getByText("Delete"));
    expect(screen.getByTestId("session-delete-confirm")).toBeTruthy();
    expect(deleteSession).not.toHaveBeenCalled();
  });

  it("orders the menu Rename, Archive, Delete with an icon on each", () => {
    mockContext({ sessions: makeSessions(2) });
    render(<SessionList />);

    openMenu(0);
    const items = within(screen.getByRole("menu")).getAllByRole("menuitem");
    expect(items.map((el) => el.textContent)).toEqual([
      "Rename",
      "Archive",
      "Delete",
    ]);
    for (const item of items) expect(item.querySelector("svg")).toBeTruthy();
  });

  it("requires confirmation before deleting", () => {
    const deleteSession = vi.fn();
    mockContext({ sessions: makeSessions(2), deleteSession });
    render(<SessionList />);

    openMenu(0);
    fireEvent.click(screen.getByText("Delete"));

    expect(deleteSession).not.toHaveBeenCalled();
    const dialog = screen.getByTestId("session-delete-confirm");
    expect(dialog.textContent).toContain("Session 0");
    expect(dialog.textContent).toMatch(/files/i);
    expect(dialog.textContent).toMatch(/transcript/i);
    // Cancel is the safe default.
    expect(document.activeElement).toBe(within(dialog).getByText("Cancel"));

    fireEvent.click(within(dialog).getByText("Cancel"));

    expect(deleteSession).not.toHaveBeenCalled();
    expect(screen.queryByTestId("session-delete-confirm")).toBeNull();
    expect(screen.getByText("Session 0")).toBeTruthy();
  });

  it("deletes only after the dialog is confirmed", async () => {
    const deleteSession = vi.fn();
    mockContext({ sessions: makeSessions(2), deleteSession });
    render(<SessionList />);

    openMenu(0);
    fireEvent.click(screen.getByText("Delete"));
    const dialog = screen.getByTestId("session-delete-confirm");
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(deleteSession).toHaveBeenCalledWith("t0"));
    expect(screen.queryByTestId("session-delete-confirm")).toBeNull();
  });

  it("cancels the delete dialog with Escape and the backdrop", () => {
    const deleteSession = vi.fn();
    mockContext({ sessions: makeSessions(2), deleteSession });
    render(<SessionList />);

    openMenu(0);
    fireEvent.click(screen.getByText("Delete"));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("session-delete-confirm")).toBeNull();

    openMenu(0);
    fireEvent.click(screen.getByText("Delete"));
    fireEvent.click(
      screen.getByTestId("session-delete-confirm").parentElement as HTMLElement
    );
    expect(screen.queryByTestId("session-delete-confirm")).toBeNull();
    expect(deleteSession).not.toHaveBeenCalled();
  });

  it("renames from the menu with Enter and a trimmed name", async () => {
    const renameSession = vi.fn().mockResolvedValue(undefined);
    mockContext({ sessions: makeSessions(2), renameSession });
    render(<SessionList />);

    openMenu(0);
    fireEvent.click(screen.getByText("Rename"));
    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    expect(input.value).toBe("Session 0");

    fireEvent.change(input, { target: { value: "  New name  " } });
    fireEvent.keyDown(input, { key: "Enter" });

    await waitFor(() =>
      expect(renameSession).toHaveBeenCalledWith("t0", "New name")
    );
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
  });

  it("cancels a rename with Escape", () => {
    const renameSession = vi.fn();
    mockContext({ sessions: makeSessions(2), renameSession });
    render(<SessionList />);

    openMenu(0);
    fireEvent.click(screen.getByText("Rename"));
    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "Discarded" } });
    fireEvent.keyDown(input, { key: "Escape" });

    expect(renameSession).not.toHaveBeenCalled();
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
    expect(screen.getByText("Session 0")).toBeTruthy();
  });

  it("rejects a whitespace-only rename", () => {
    const renameSession = vi.fn();
    mockContext({ sessions: makeSessions(2), renameSession });
    render(<SessionList />);

    openMenu(0);
    fireEvent.click(screen.getByText("Rename"));
    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(renameSession).not.toHaveBeenCalled();
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
    expect(screen.getByText("Session 0")).toBeTruthy();
  });

  it("opens the rename input by double-clicking the title", () => {
    mockContext({ sessions: makeSessions(2) });
    render(<SessionList />);

    fireEvent.doubleClick(screen.getByText("Session 0"));

    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    expect(input.value).toBe("Session 0");
  });

  it("commits a renamed title on blur", async () => {
    const renameSession = vi.fn().mockResolvedValue(undefined);
    mockContext({ sessions: makeSessions(2), renameSession });
    render(<SessionList />);

    fireEvent.doubleClick(screen.getByText("Session 0"));
    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "  Blurred name  " } });
    fireEvent.blur(input);

    await waitFor(() =>
      expect(renameSession).toHaveBeenCalledWith("t0", "Blurred name")
    );
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
  });

  it("commits once on Enter even if a blur follows", async () => {
    const renameSession = vi.fn().mockResolvedValue(undefined);
    mockContext({ sessions: makeSessions(2), renameSession });
    render(<SessionList />);

    fireEvent.doubleClick(screen.getByText("Session 0"));
    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "Entered name" } });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.blur(input);

    await waitFor(() =>
      expect(renameSession).toHaveBeenCalledWith("t0", "Entered name")
    );
    expect(renameSession).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
  });

  it("does not commit when a blur follows Escape", () => {
    const renameSession = vi.fn();
    mockContext({ sessions: makeSessions(2), renameSession });
    render(<SessionList />);

    fireEvent.doubleClick(screen.getByText("Session 0"));
    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "Discarded by blur" } });
    fireEvent.keyDown(input, { key: "Escape" });
    fireEvent.blur(input);

    expect(renameSession).not.toHaveBeenCalled();
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
    expect(screen.getByText("Session 0")).toBeTruthy();
  });

  it("reverts a whitespace-only rename on blur", () => {
    const renameSession = vi.fn();
    mockContext({ sessions: makeSessions(2), renameSession });
    render(<SessionList />);

    fireEvent.doubleClick(screen.getByText("Session 0"));
    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.blur(input);

    expect(renameSession).not.toHaveBeenCalled();
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
    expect(screen.getByText("Session 0")).toBeTruthy();
  });

  it("archives a session from the menu", () => {
    const archiveSession = vi.fn();
    mockContext({ sessions: makeSessions(2), archiveSession });
    render(<SessionList />);

    openMenu(0);
    fireEvent.click(screen.getByText("Archive"));

    expect(archiveSession).toHaveBeenCalledWith("t0");
  });

  it("renders the menu in a portal on document.body, outside the scroll row", () => {
    mockContext({ sessions: makeSessions(2) });
    render(<SessionList />);

    openMenu(0);
    const menu = screen.getByRole("menu");

    // Portalled out of the overflow-y-auto list, which clips absolute children.
    expect(menu.parentElement).toBe(document.body);
    expect(menu.style.position).toBe("fixed");
  });

  it("keeps a portalled menu item clickable through the outside-click handler", () => {
    const archiveSession = vi.fn();
    mockContext({ sessions: makeSessions(2), archiveSession });
    render(<SessionList />);

    openMenu(0);
    const item = screen.getByText("Archive");
    // A real click fires mousedown first; the portalled menu must count as inside.
    fireEvent.mouseDown(item);
    fireEvent.click(item);

    expect(archiveSession).toHaveBeenCalledWith("t0");
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("closes the menu on Escape and re-anchors it on scroll", () => {
    mockContext({ sessions: makeSessions(2) });
    render(<SessionList />);

    openMenu(0);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();

    openMenu(0);
    // A scroll elsewhere (the transcript auto-scrolls on every sync tick) must
    // not dismiss a menu the user just opened: the fixed menu follows its row.
    fireEvent.scroll(window);
    expect(screen.queryByRole("menu")).not.toBeNull();
  });

  it("overlays the sidebar actions on the row instead of reserving a column", () => {
    mockContext({ sessions: makeSessions(2) });
    render(<SessionList />);

    const trigger = screen.getAllByTestId("session-menu")[0];
    const actions = trigger.parentElement as HTMLElement;
    const row = trigger.closest(".group") as HTMLElement;

    // The row is the positioning context; the actions leave the flex flow.
    expect(row.className).toContain("relative");
    expect(actions.className).toContain("absolute");
    expect(actions.className).toContain("right-1");
    expect(actions.className).toContain("top-1/2");
    expect(actions.className).toContain("-translate-y-1/2");
    // Opaque under the ⋯ so it masks the timestamp when revealed on hover.
    expect(trigger.className).toContain("bg-stone-100");
  });

  it("gives the active row's ⋯ button the active-row background", () => {
    mockContext({ sessions: makeSessions(2), currentSessionId: "t1" });
    render(<SessionList />);

    const buttons = screen.getAllByTestId("session-menu");
    expect(buttons[0].className).toContain("bg-stone-100");
    expect(buttons[1].className).toContain("bg-stone-200");
  });
});

describe("SessionList title click vs double-click", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("double-clicking an inactive title renames without switching sessions", () => {
    vi.useFakeTimers();
    const switchSession = vi.fn();
    mockContext({ sessions: makeSessions(2), switchSession, currentSessionId: "t1" });
    render(<SessionList />);

    const title = screen.getByText("Session 0");
    fireEvent.click(title, { detail: 1 });
    fireEvent.click(title, { detail: 1 });
    fireEvent.doubleClick(title);

    const input = screen.getByTestId("session-rename-input") as HTMLInputElement;
    expect(input.value).toBe("Session 0");
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(switchSession).not.toHaveBeenCalled();
  });

  it("double-clicking the active title renames without switching sessions", () => {
    vi.useFakeTimers();
    const switchSession = vi.fn();
    mockContext({ sessions: makeSessions(2), switchSession, currentSessionId: "t0" });
    render(<SessionList />);

    const title = screen.getByText("Session 0");
    fireEvent.click(title, { detail: 1 });
    fireEvent.click(title, { detail: 1 });
    fireEvent.doubleClick(title);

    expect(screen.getByTestId("session-rename-input")).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(switchSession).not.toHaveBeenCalled();
  });

  it("single-clicking a title switches sessions after the delay without renaming", () => {
    vi.useFakeTimers();
    const switchSession = vi.fn();
    mockContext({ sessions: makeSessions(2), switchSession });
    render(<SessionList />);

    fireEvent.click(screen.getByText("Session 0"), { detail: 1 });
    expect(switchSession).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(250);
    });
    expect(switchSession).toHaveBeenCalledWith("t0");
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
  });

  it("keyboard activation still switches immediately", () => {
    vi.useFakeTimers();
    const switchSession = vi.fn();
    mockContext({ sessions: makeSessions(2), switchSession });
    render(<SessionList />);

    // Keyboard activation produces a synthetic click with detail 0.
    fireEvent.click(screen.getByText("Session 0"));

    expect(switchSession).toHaveBeenCalledWith("t0");
    expect(screen.queryByTestId("session-rename-input")).toBeNull();
  });
});

describe("SessionList hover prefetch", () => {
  it("prefetches the state URL once on pointerenter of an inactive row", () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);
    mockContext({ sessions: makeSessions(2), currentSessionId: "t1" });
    render(<SessionList />);

    const row = screen.getByText("Session 0").closest(".group") as HTMLElement;
    fireEvent.pointerEnter(row, { pointerType: "mouse" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith("/api/sessions/t0/state?limit=30");

    fireEvent.pointerEnter(row, { pointerType: "mouse" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("does not prefetch the active row", () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);
    mockContext({ sessions: makeSessions(2), currentSessionId: "t0" });
    render(<SessionList />);

    const row = screen.getByText("Session 0").closest(".group") as HTMLElement;
    fireEvent.pointerEnter(row, { pointerType: "mouse" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not prefetch on touch", () => {
    class FakePointerEvent extends MouseEvent {
      pointerType: string;
      constructor(type: string, init: PointerEventInit = {}) {
        super(type, init);
        this.pointerType = init.pointerType ?? "";
      }
    }
    vi.stubGlobal("PointerEvent", FakePointerEvent);
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);
    mockContext({ sessions: makeSessions(2), currentSessionId: "t1" });
    render(<SessionList />);

    const row = screen.getByText("Session 0").closest(".group") as HTMLElement;
    fireEvent.pointerEnter(row, { pointerType: "touch" });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
