import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { SubAgentMonitor } from "./index";

// The component consumes CopilotKit's per-thread agent state; stub it with
// per-test task maps. Streamdown is a third-party markdown renderer — mock it
// so the tests assert the component's own rendering, not the renderer's.
const mocks = vi.hoisted(() => ({
  tasks: {} as Record<string, unknown>,
}));

vi.mock("@copilotkit/react-core/v2", () => ({
  useAgent: () => ({ agent: { state: { async_tasks: mocks.tasks } } }),
  UseAgentUpdate: { OnStateChanged: "onStateChanged" },
}));

vi.mock("streamdown", () => ({
  Streamdown: ({ children }: { children: ReactNode }) => (
    <span data-testid="streamdown">{children}</span>
  ),
}));

function task(overrides: Record<string, unknown>) {
  return {
    task_id: "task-1",
    agent_name: "seurat_qc_agent",
    thread_id: "thread-1",
    run_id: "run-1",
    status: "running",
    created_at: new Date().toISOString(),
    ...overrides,
  };
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  mocks.tasks = {};
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
});

describe("SubAgentMonitor", () => {
  it("lists tasks with human-readable status labels", () => {
    mocks.tasks = {
      "task-1": task({ status: "completed" }),
      "task-2": task({ agent_name: "viz_agent", status: "running" }),
    };

    render(<SubAgentMonitor threadId="thread-1" />);

    expect(screen.getByText("seurat_qc_agent")).toBeTruthy();
    expect(screen.getByText("viz_agent")).toBeTruthy();
    // Regression for the completed-status fix: "completed" → "Done"
    expect(screen.getByText("Done")).toBeTruthy();
    expect(screen.getByText("Running")).toBeTruthy();
    expect(screen.getByText("1 running")).toBeTruthy();
    expect(screen.getByText("2 total")).toBeTruthy();
  });

  it("shows the empty state when no tasks exist", () => {
    render(<SubAgentMonitor threadId="thread-1" />);
    expect(screen.getByText("No active subagents")).toBeTruthy();
    expect(screen.getByText("0 total")).toBeTruthy();
  });

  it("opens the results popup for a completed task and fetches its messages", async () => {
    mocks.tasks = { "task-1": task({ status: "completed" }) };
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({
        messages: [
          { id: "m1", role: "user", content: "cluster the cells" },
          { id: "m2", role: "assistant", content: "22 clusters across 43,857 cells" },
        ],
      }),
    });

    render(<SubAgentMonitor threadId="thread-1" />);
    fireEvent.click(screen.getByText("seurat_qc_agent"));

    // Last message always visible; earlier ones collapsed behind the summary.
    expect(await screen.findByText("22 clusters across 43,857 cells")).toBeTruthy();
    expect(screen.getByText("1 earlier message")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith("/api/subagent-result", expect.objectContaining({
      method: "POST",
    }));

    // Escape closes the popup.
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByText("22 clusters across 43,857 cells")).toBeNull();
  });

  it("does not open the popup for a non-terminal task", () => {
    mocks.tasks = { "task-1": task({ status: "running" }) };
    // The running task triggers the status poll; keep it a no-op.
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({ statuses: {} }),
    });

    const { container } = render(<SubAgentMonitor threadId="thread-1" />);
    fireEvent.click(screen.getByText("seurat_qc_agent"));

    expect(container.querySelector(".z-50")).toBeNull();
    expect(screen.queryByText("No messages found")).toBeNull();
    // Only the status poll may have run — never a result fetch.
    expect(fetchMock.mock.calls.some(([url]) => url === "/api/subagent-result")).toBe(false);
  });

  it("sends the task's graph id so the route can heal a lost registry entry", async () => {
    mocks.tasks = {
      "task-1": task({ agent_name: "insights_agent", status: "completed" }),
    };
    fetchMock.mockResolvedValue({ ok: true, json: async () => ({ messages: [] }) });

    render(<SubAgentMonitor threadId="thread-1" />);
    fireEvent.click(screen.getByText("insights_agent"));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url]) => url === "/api/subagent-result"
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(call![1].body)).toEqual({
        thread_id: "thread-1",
        graph_id: "insights_agent",
      });
    });
  });

  it("omits graph_id when agent_name is not a graph key", async () => {
    mocks.tasks = { "task-1": task({ status: "completed" }) };
    fetchMock.mockResolvedValue({ ok: true, json: async () => ({ messages: [] }) });

    render(<SubAgentMonitor threadId="thread-1" />);
    fireEvent.click(screen.getByText("seurat_qc_agent"));

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(
        ([url]) => url === "/api/subagent-result"
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(call![1].body)).toEqual({ thread_id: "thread-1" });
    });
  });

  it("shows the fetch error inside the popup", async () => {    mocks.tasks = { "task-1": task({ status: "completed" }) };
    fetchMock.mockResolvedValue({
      ok: false,
      json: async () => ({ error: "backend exploded" }),
    });

    render(<SubAgentMonitor threadId="thread-1" />);
    fireEvent.click(screen.getByText("seurat_qc_agent"));

    expect(await screen.findByText("backend exploded")).toBeTruthy();
  });

  it("polls /api/subagent-status while a task is running", async () => {
    mocks.tasks = { "task-1": task({ status: "pending" }) };
    fetchMock.mockResolvedValue({
      ok: true,
      json: async () => ({ statuses: { "task-1": "running" } }),
    });

    render(<SubAgentMonitor threadId="thread-1" />);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith("/api/subagent-status", expect.objectContaining({
        method: "POST",
      }));
    });
    // Polled status overrides the agent-state status.
    await waitFor(() => expect(screen.getByText("Running")).toBeTruthy());
  });

  it("sizes the list body the same with 0 tasks and with 8", () => {
    mocks.tasks = {};
    render(<SubAgentMonitor threadId="thread-1" />);
    const empty = screen.getByText("No active subagents").parentElement as HTMLElement;
    expect(empty.className).toContain("h-40");
    cleanup();

    mocks.tasks = Object.fromEntries(
      Array.from({ length: 8 }, (_, i) => [
        `task-${i}`,
        task({ task_id: `task-${i}`, thread_id: `thread-${i}`, status: "completed" }),
      ])
    );
    render(<SubAgentMonitor threadId="thread-1" />);
    const body = screen
      .getAllByText("seurat_qc_agent")[0]
      .closest(".h-40") as HTMLElement;
    expect(body).toBeTruthy();
  });

  it("delegates anchor jumps to onJumpToAnchor with the subagent anchor id", async () => {
    mocks.tasks = { "task-1": task({ status: "completed" }) };
    const onJumpToAnchor = vi.fn().mockResolvedValue(true);

    render(
      <SubAgentMonitor threadId="thread-1" onJumpToAnchor={onJumpToAnchor} />
    );

    // No transcript anchor in the document yet — the row says so.
    fireEvent.click(
      screen.getByTitle("Not loaded yet — click to load and scroll")
    );

    await waitFor(() =>
      expect(onJumpToAnchor).toHaveBeenCalledWith("subagent-thread-1")
    );
  });

  it("dims an agent whose transcript anchor is not loaded", () => {
    mocks.tasks = { "task-1": task({ status: "completed" }) };

    render(<SubAgentMonitor threadId="thread-1" />);

    const name = screen.getByText("seurat_qc_agent");
    expect(name.className).toContain("text-stone-400");
    expect(name.className).toContain("font-medium");
    expect(
      screen.getByTitle("Not loaded yet — click to load and scroll")
    ).toBeTruthy();
  });

  it("highlights an agent whose transcript anchor is rendered", () => {
    mocks.tasks = { "task-1": task({ status: "completed" }) };
    const anchor = document.createElement("div");
    anchor.id = "subagent-thread-1";
    document.body.appendChild(anchor);

    try {
      render(<SubAgentMonitor threadId="thread-1" />);

      const name = screen.getByText("seurat_qc_agent");
      expect(name.className).toContain("text-stone-700");
      expect(screen.getByTitle("Scroll to chat")).toBeTruthy();
    } finally {
      anchor.remove();
    }
  });
});
