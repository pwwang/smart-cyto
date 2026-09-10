import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup, act } from "@testing-library/react";
import type { ReactNode } from "react";
import { ToolReasoning } from "./tool-rendering";

// Streamdown is a third-party markdown renderer — mock it so these tests assert
// which output path the component chose, not how the renderer formats it.
vi.mock("streamdown", () => ({
  Streamdown: ({ children }: { children: ReactNode }) => (
    <span data-testid="streamdown">{children}</span>
  ),
}));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function dot() {
  return screen.getByTestId("tool-status-dot");
}

/** jsdom ships no clipboard; the component writes through navigator.clipboard. */
function stubClipboard() {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText },
    configurable: true,
  });
  return writeText;
}

describe("ToolReasoning rail", () => {
  it("renders a running call with an amber dot, expanded", () => {
    render(
      <ToolReasoning
        name="run_seurat_prep"
        status="executing"
        args={{ npcs: 30 }}
      />
    );

    expect(dot().className).toContain("bg-amber-600");
    expect(dot().className).toContain("animate-pulse");
    // Running calls open themselves so their arguments are already visible.
    expect(screen.getByText("npcs:")).toBeTruthy();
  });

  it("treats inProgress as running too", () => {
    render(<ToolReasoning name="discover_dataset" status="inProgress" args={{}} />);

    expect(dot().className).toContain("bg-amber-600");
  });

  it("renders a finished call collapsed, with the result's first line as the summary", () => {
    render(
      <ToolReasoning
        name="discover_dataset"
        status="complete"
        args={{ path: "./data" }}
        result={"12 samples · 3 groups\nwrote samples.tsv"}
      />
    );

    expect(dot().className).toContain("bg-emerald-600");
    expect(screen.getByText("12 samples · 3 groups")).toBeTruthy();
    // Collapsed: the argument rows stay behind a click.
    expect(screen.queryByText("path:")).toBeNull();
  });

  it("peeks at a JSON result's own message rather than its opening brace", () => {
    render(
      <ToolReasoning
        name="call_scplotter_function"
        status="complete"
        result={'{\n  "status": "success",\n  "content": "/resource/plot.png"\n}'}
      />
    );

    expect(screen.getByText("/resource/plot.png")).toBeTruthy();
  });

  it("condenses the arguments to one line and skips the injected session id", () => {
    render(
      <ToolReasoning
        name="run_seurat_prep"
        status="executing"
        args={{
          session_id: "01a08b7b-ffd1-7ed3-b3e1-14702d4d9726",
          npcs: 30,
          resolutions: [0.4, 0.5, 0.8],
        }}
      />
    );

    // The row carries the condensed line; the full session id is only in the
    // expanded argument list, which is a sibling of the row.
    const row = screen.getByTestId("tool-row-toggle").textContent ?? "";
    expect(row).toContain("npcs 30 · 3 resolutions");
    expect(row).not.toContain("01a08b7b");
  });

  it("shows a failed call expanded, in rose, without a click", () => {
    render(
      <ToolReasoning
        name="call_scplotter_function"
        status="complete"
        args={{ function_name: "CellDimPlot" }}
        result={
          '{"status": "error", "guard": "unknown_argument", "content": "Unknown argument \'group.by\' — did you mean \'group_by\'?"}'
        }
      />
    );

    expect(dot().className).toContain("bg-rose-600");
    expect(
      screen.getByText(
        "Unknown argument 'group.by' — did you mean 'group_by'?"
      )
    ).toBeTruthy();
  });

  it("keeps a failed call expanded even when its row is clicked", () => {
    const { container } = render(
      <ToolReasoning
        name="run_r_code"
        status="complete"
        args={{ code: "system('ls')" }}
        result={'{"status": "error", "content": "denied"}'}
      />
    );

    const button = container.querySelector("button")!;
    // The row is inert while failed — errors must not be hidable by a stray click.
    expect(button.disabled).toBe(true);
    fireEvent.click(button);
    expect(screen.getByText("denied")).toBeTruthy();
  });

  it("does not read an ordinary result as a failure", () => {
    render(
      <ToolReasoning
        name="edit_sampletable"
        status="complete"
        result={'{"status": "success", "content": "12 samples written"}'}
      />
    );

    expect(dot().className).toContain("bg-emerald-600");
  });

  it("toggles a finished call's detail on click", () => {
    render(
      <ToolReasoning
        name="discover_dataset"
        status="complete"
        args={{ path: "./data" }}
        result="12 samples"
      />
    );

    expect(screen.queryByText("path:")).toBeNull();

    fireEvent.click(screen.getByTestId("tool-row-toggle"));
    expect(screen.getByText("path:")).toBeTruthy();

    fireEvent.click(screen.getByTestId("tool-row-toggle"));
    expect(screen.queryByText("path:")).toBeNull();
  });
});

describe("ToolReasoning subagent branch", () => {
  const spawn = {
    name: "start_async_task",
    status: "complete",
    args: {
      subagent_type: "seurat_prep_agent",
      description: "Run the standard unsupervised clustering workflow",
    },
    result: "Launched async subagent. task_id: 01a08b7d-3d1b",
    anchorId: "subagent-01a08b7d-3d1b",
  };

  it("labels the row with the subagent type and chips it", () => {
    render(<ToolReasoning {...spawn} />);

    expect(
      screen.getByText("start_async_task (seurat_prep_agent)")
    ).toBeTruthy();
    expect(screen.getByText("subagent")).toBeTruthy();
  });

  it("keeps the scroll anchor the SubAgentMonitor targets", () => {
    const { container } = render(<ToolReasoning {...spawn} />);

    expect(container.querySelector("#subagent-01a08b7d-3d1b")).toBeTruthy();
  });

  it("renders a subagent result on a branched dashed rail as markdown", () => {
    render(
      <ToolReasoning
        name="task"
        status="complete"
        args={{ subagent_type: "discover_dataset_agent" }}
        result={"## Found 12 samples\n\n- Control 4\n- CT 4"}
      />
    );

    // A finished call stays collapsed until asked, subagent or not.
    fireEvent.click(screen.getByTestId("tool-row-toggle"));
    const streamdown = screen.getByTestId("streamdown");
    expect(streamdown.textContent).toContain("## Found 12 samples");
    // The branch is the dashed-rail group, not the filled argument surface.
    expect(streamdown.closest(".border-dashed")).toBeTruthy();
  });

  it("does not treat an ordinary tool as a subagent", () => {
    render(
      <ToolReasoning name="run_r_code" status="running" args={{ code: "nrow(data)" }} />
    );

    expect(screen.queryByText("subagent")).toBeNull();
    expect(screen.queryByTestId("streamdown")).toBeNull();
  });
});

describe("ToolReasoning copy button", () => {
  it("offers exactly one copy control on the row", () => {
    render(
      <ToolReasoning
        name="run_seurat_prep"
        status="complete"
        args={{ npcs: 30 }}
        result="clustered"
      />
    );

    expect(screen.getAllByTestId("tool-copy-button")).toHaveLength(1);
    // It is the row's own control, not the message toolbar's: CopilotKit's
    // per-message copy button is rendered by the chat, not by this component.
    expect(screen.getByTestId("tool-copy-button").closest("[data-state]")).toBe(
      screen.getByTestId("tool-status-dot").closest("[data-state]")
    );
  });

  it("copies the call, its arguments and their values as readable text", () => {
    const writeText = stubClipboard();
    // Hoisted rather than inlined as `result={'{…}'}`: esbuild's TSX parser
    // rejects that brace-heavy literal when a bracketed expression follows it.
    const result = '{"status":"success","content":"12 samples"}';
    render(
      <ToolReasoning
        name="run_seurat_prep"
        status="complete"
        args={{
          session_id: "01a08b7b-ffd1-7ed3-b3e1-14702d4d9726",
          npcs: 30,
          resolutions: [0.4, 0.5, 0.8],
        }}
        result={result}
      />
    );

    fireEvent.click(screen.getByTestId("tool-copy-button"));

    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText.mock.calls[0][0]).toBe(
      [
        "run_seurat_prep",
        "npcs: 30",
        "resolutions: [0.4,0.5,0.8]",
        "",
        "{",
        '  "status": "success",',
        '  "content": "12 samples"',
        "}",
      ].join("\n")
    );
  });

  it("copies a non-JSON result verbatim, and nothing but the name when there are no arguments", () => {
    const writeText = stubClipboard();
    render(
      <ToolReasoning
        name="check_mcp"
        status="complete"
        result={"local MCP server\nusing stdio transport"}
      />
    );

    fireEvent.click(screen.getByTestId("tool-copy-button"));

    expect(writeText.mock.calls[0][0]).toBe(
      "check_mcp\n\nlocal MCP server\nusing stdio transport"
    );
  });

  it("ticks for a moment, then goes back to the copy icon", async () => {
    vi.useFakeTimers();
    stubClipboard();
    render(
      <ToolReasoning name="discover_dataset" status="complete" args={{ path: "./data" }} />
    );

    fireEvent.click(screen.getByTestId("tool-copy-button"));
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.getByLabelText("Copied")).toBeTruthy();

    act(() => {
      vi.advanceTimersByTime(1500);
    });
    expect(screen.getByLabelText("Copy tool call")).toBeTruthy();
  });

  it("stays on the copy icon when the clipboard refuses", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn().mockRejectedValue(new Error("denied"));
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    render(
      <ToolReasoning name="discover_dataset" status="complete" args={{ path: "./data" }} />
    );

    fireEvent.click(screen.getByTestId("tool-copy-button"));
    await act(async () => {
      await Promise.resolve();
    });

    expect(writeText).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Copy tool call")).toBeTruthy();
  });

  it("has nothing to copy on a row with no detail", () => {
    render(<ToolReasoning name="discover_dataset" status="inProgress" args={{}} />);

    expect(screen.queryByTestId("tool-copy-button")).toBeNull();
  });

  it("keeps the copy control on a failed row, whose row button is inert", () => {
    stubClipboard();
    render(
      <ToolReasoning
        name="run_r_code"
        status="complete"
        args={{ code: "system('ls')" }}
        result={'{"status": "error", "content": "denied"}'}
      />
    );

    // The row toggle is disabled for errors; the copy control must not be, or
    // the error could not be pasted anywhere.
    expect((screen.getByTestId("tool-row-toggle") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId("tool-copy-button") as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("ToolReasoning timing", () => {
  it("renders no elapsed time — CopilotKit v2 passes no duration", () => {
    const { container } = render(
      <ToolReasoning
        name="discover_dataset"
        status="complete"
        args={{ npcs: 30 }}
        result="12 samples"
      />
    );

    // A fabricated or estimated timer (e.g. "0.4s", "4m 12s") would land here.
    expect(container.textContent).not.toMatch(/\d+(\.\d+)?\s?(ms|s|m)\b/);
  });
});
