import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import type { ReactNode } from "react";
import { ArtifactPanel, formatSize } from "./index";
import type { ArtifactPreviewState } from "@/hooks/use-artifact-preview";
import {
  PREVIEWABLE_KINDS,
  type Artifact,
} from "@/hooks/use-artifacts";

// The panel renders whatever the hook reports; stub it per test so the
// grouping, formatting and state branches are asserted directly.
const mocks = vi.hoisted(() => ({
  state: {
    artifacts: [] as Artifact[],
    isLoading: false,
    error: null as string | null,
    refresh: vi.fn(),
  },
  // Every `relPath` the panel asked the agent for. Empty means nothing was
  // fetched — which is the assertion the "lazy" tests hang on.
  previewCalls: [] as string[],
  preview: { status: "loading" } as ArtifactPreviewState,
}));

vi.mock("@/hooks/use-artifacts", () => ({
  useArtifacts: () => mocks.state,
  PREVIEWABLE_KINDS: new Set(["table", "report", "markdown", "data", "log"]),
}));

vi.mock("@/hooks/use-artifact-preview", () => ({
  useArtifactPreview: (_sessionId: string | null, relPath: string) => {
    mocks.previewCalls.push(relPath);
    return mocks.preview;
  },
}));

vi.mock("streamdown", () => ({
  Streamdown: ({ children }: { children: ReactNode }) => (
    <span data-testid="streamdown">{children}</span>
  ),
}));

function showPreview(preview: ArtifactPreviewState) {
  mocks.preview = preview;
}

/** The shape the agent returns for a `kind`. */
function previewFor(
  overrides: Partial<Extract<ArtifactPreviewState, { status: "ready" }>["preview"]>
) {
  showPreview({
    status: "ready",
    preview: {
      previewable: true,
      kind: "table",
      rel_path: "cluster_markers.csv",
      size: 1024,
      total_size: 1024,
      mime: "text/csv",
      truncated: false,
      bytes_read: 1024,
      lines_shown: 3,
      total_lines: 3,
      ...overrides,
    },
  });
}

function artifact(overrides: Partial<Artifact> = {}): Artifact {
  const name = overrides.name ?? "8.png";
  return {
    name,
    rel_path: `seurat_analysis-output/${name}`,
    url: `/resource/wdir/.smart-cyto/s1/seurat_analysis-output/${name}`,
    kind: "plot",
    ext: ".png",
    size: 1024,
    mtime: new Date(Date.now() - 2 * 3600 * 1000).toISOString(),
    ...overrides,
  };
}

beforeEach(() => {
  mocks.state.artifacts = [];
  mocks.state.isLoading = false;
  mocks.state.error = null;
  mocks.state.refresh = vi.fn();
  mocks.previewCalls = [];
  mocks.preview = { status: "loading" };
});

afterEach(cleanup);

describe("formatSize", () => {
  it("reports bytes and scales up the unit", () => {
    expect(formatSize(0)).toBe("0 B");
    expect(formatSize(999)).toBe("999 B");
    expect(formatSize(1024)).toBe("1.0 KB");
    expect(formatSize(1536)).toBe("1.5 KB");
    expect(formatSize(400 * 1024 * 1024)).toBe("400 MB");
    expect(formatSize(2.5 * 1024 * 1024 * 1024)).toBe("2.5 GB");
  });
});

describe("ArtifactPanel", () => {
  it("groups artifacts by kind, with the session files tucked away", () => {
    mocks.state.artifacts = [
      artifact({ name: "8.png", kind: "plot" }),
      artifact({ name: "samples.tsv", kind: "table", ext: ".tsv" }),
      artifact({ name: "seurat_object.qs2", kind: "object", ext: ".qs2" }),
      artifact({ name: "qc_report.html", kind: "report", ext: ".html" }),
      artifact({ name: "seurat_object.json", kind: "data", ext: ".json" }),
      artifact({ name: "seurat_analysis.log", kind: "log", ext: ".log" }),
      artifact({ name: "seurat_analysis.db", kind: "internal", ext: ".db" }),
    ];

    const { container } = render(<ArtifactPanel sessionId="s1" />);

    expect(screen.getByText("Plots")).toBeTruthy();
    expect(screen.getByText("Tables")).toBeTruthy();
    expect(screen.getByText("Objects")).toBeTruthy();
    expect(screen.getByText("Reports & data")).toBeTruthy();
    expect(screen.getByText("Session files")).toBeTruthy();

    expect(screen.getByText("8.png")).toBeTruthy();
    expect(screen.getByText("samples.tsv")).toBeTruthy();
    expect(screen.getByText("qc_report.html")).toBeTruthy();
    expect(screen.getByText("seurat_object.json")).toBeTruthy();

    // Session files start collapsed — the log and the job queue are noise.
    expect(screen.queryByText("seurat_analysis.log")).toBeNull();
    expect(screen.queryByText("seurat_analysis.db")).toBeNull();

    fireEvent.click(screen.getByText("Session files"));
    expect(screen.getByText("seurat_analysis.log")).toBeTruthy();
    expect(screen.getByText("seurat_analysis.db")).toBeTruthy();

    // The count in the header covers everything, hidden groups included.
    expect(screen.getByTitle("Artifacts").textContent).toBe("7");

    // Each kind gets its own icon (lucide names them by file — the FileJson
    // glyph is lucide's `file-braces`). Plots are the exception: they render
    // as a thumbnail tile rather than a row, so they carry no kind icon.
    expect(container.querySelector("svg.lucide-table")).toBeTruthy();
    expect(container.querySelector("svg.lucide-boxes")).toBeTruthy();
    expect(container.querySelector("svg.lucide-file-text")).toBeTruthy();
    expect(container.querySelector("svg.lucide-file-braces")).toBeTruthy();
    expect(container.querySelector("svg.lucide-scroll-text")).toBeTruthy();
    expect(container.querySelector("svg.lucide-database")).toBeTruthy();
  });

  it("shows size, relative time and a download link per artifact", () => {
    mocks.state.artifacts = [
      artifact({ name: "cluster_markers.csv", kind: "table", size: 2097152 }),
    ];

    render(<ArtifactPanel sessionId="s1" />);

    expect(screen.getByText("2.0 MB")).toBeTruthy();
    expect(screen.getByText("2h ago")).toBeTruthy();

    const link = screen.getByTitle("Download cluster_markers.csv");
    expect(link.getAttribute("href")).toBe(
      "/resource/wdir/.smart-cyto/s1/seurat_analysis-output/cluster_markers.csv"
    );
    expect(link.hasAttribute("download")).toBe(true);
  });

  it("shows the empty state before the agent has written anything", () => {
    render(<ArtifactPanel sessionId="s1" />);

    expect(
      screen.getByText("No artifacts yet — they appear here as the agent works.")
    ).toBeTruthy();
    expect(screen.getByTitle("Artifacts").textContent).toBe("0");
  });

  it("shows a skeleton while the first load is in flight", () => {
    mocks.state.isLoading = true;

    const { container } = render(<ArtifactPanel sessionId="s1" />);

    expect(screen.getByTestId("artifact-skeleton")).toBeTruthy();
    expect(
      screen.getByRole("status", { name: "Loading artifacts" })
    ).toBeTruthy();
    expect(container.querySelector(".animate-spin")).toBeNull();
    expect(screen.queryByText(/No artifacts yet/)).toBeNull();
  });

  it("shows the error next to the artifacts already listed", () => {
    mocks.state.artifacts = [artifact({ name: "8.png" })];
    mocks.state.error = "Artifacts request failed (500)";

    render(<ArtifactPanel sessionId="s1" />);

    expect(screen.getByText("Artifacts request failed (500)")).toBeTruthy();
    expect(screen.getByText("8.png")).toBeTruthy();
  });

  it("enlarges a plot in an overlay and closes it on Escape", () => {
    mocks.state.artifacts = [artifact({ name: "24.png" })];

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Enlarge 24.png"));

    const overlay = document.querySelector(".z-50");
    expect(overlay).toBeTruthy();
    // The overlay names the file by its path within the session.
    expect(screen.getByText("seurat_analysis-output/24.png")).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(document.querySelector(".z-50")).toBeNull();
  });

  it("shows a placeholder in the plot preview until the image loads", () => {
    mocks.state.artifacts = [artifact({ name: "24.png" })];

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Enlarge 24.png"));

    expect(screen.getByTestId("preview-image-skeleton")).toBeTruthy();
    const img = document.querySelector(".z-50 img") as HTMLImageElement;
    expect(img.className).toContain("opacity-0");

    fireEvent.load(img);

    expect(screen.queryByTestId("preview-image-skeleton")).toBeNull();
    expect(img.className).toContain("opacity-100");
  });

  it("refreshes on demand", () => {
    mocks.state.artifacts = [artifact({ name: "8.png" })];

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Refresh artifacts"));

    expect(mocks.state.refresh).toHaveBeenCalledTimes(1);
  });
});

describe("ArtifactPanel preview", () => {
  const table = artifact({
    name: "cluster_markers.csv",
    rel_path: "cluster_markers.csv",
    kind: "table",
    ext: ".csv",
  });
  const qs2 = artifact({
    name: "seurat_object.qs2",
    rel_path: "seurat_object.qs2",
    kind: "object",
    ext: ".qs2",
    size: 400724801,
  });

  it("fetches nothing until a row is clicked", () => {
    mocks.state.artifacts = [table, qs2];

    render(<ArtifactPanel sessionId="s1" />);

    // The 5 s poll refreshes the listing; it must never drag a preview with
    // it, and a row that is merely on screen must not be fetched.
    expect(mocks.previewCalls).toEqual([]);
  });

  it("opens a table preview on click, in the overlay", () => {
    mocks.state.artifacts = [table];
    previewFor({
      kind: "table",
      columns: ["cluster", "gene"],
      rows: [
        ["0", "CD3D"],
        ["1", "IL7R"],
      ],
    });

    const { container } = render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview cluster_markers.csv"));

    expect(mocks.previewCalls).toEqual(["cluster_markers.csv"]);
    expect(document.querySelector(".z-50")).toBeTruthy();

    const table_ = container.querySelector("table")!;
    expect(table_).toBeTruthy();
    // Header row distinguished from the body.
    expect([...table_.querySelectorAll("th")].map((c) => c.textContent)).toEqual(
      ["cluster", "gene"]
    );
    expect([...table_.querySelectorAll("td")].map((c) => c.textContent)).toEqual(
      ["0", "CD3D", "1", "IL7R"]
    );
  });

  it("renders markdown through Streamdown", () => {
    mocks.state.artifacts = [
      artifact({ name: "notes.md", rel_path: "notes.md", kind: "markdown", ext: ".md" }),
    ];
    previewFor({ kind: "markdown", text: "# Notes\n\nSome **markdown**." });

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview notes.md"));

    expect(screen.getByTestId("streamdown").textContent).toContain(
      "Some **markdown**."
    );
  });

  it.each([
    ["json", "data", ".json", '{\n  "stage": "modified"\n}'],
    ["log", "log", ".log", "load ok\nqc ok"],
  ])("renders %s as preformatted text", (_label, kind, ext, text) => {
    mocks.state.artifacts = [
      artifact({
        name: `file${ext}`,
        rel_path: `file${ext}`,
        kind: kind as Artifact["kind"],
        ext,
      }),
    ];
    previewFor({ kind, text });

    const { container } = render(<ArtifactPanel sessionId="s1" />);
    // Logs are tucked into the collapsed Session files group — expand it, as
    // a user would.
    if (kind === "log") fireEvent.click(screen.getByText("Session files"));
    fireEvent.click(screen.getByTitle(`Preview file${ext}`));

    expect(container.querySelector("pre")?.textContent).toBe(text);
  });

  it("renders an HTML report in a sandboxed iframe", () => {
    mocks.state.artifacts = [
      artifact({
        name: "qc_report.html",
        rel_path: "seurat_analysis-output/qc_report.html",
        kind: "report",
        ext: ".html",
      }),
    ];
    previewFor({ kind: "report", text: "<html><body>QC</body></html>" });

    const { container } = render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview qc_report.html"));

    const iframe = container.querySelector("iframe")!;
    expect(iframe).toBeTruthy();
    // Scripts stay off: report HTML cannot run code in the app.
    const sandbox = iframe.getAttribute("sandbox")!;
    expect(sandbox).not.toContain("allow-scripts");
    // Same-origin IS required: a report embeds its figures as /resource URLs,
    // and `sandbox=""` gives the frame an opaque origin, so every image
    // request is refused and the preview renders blank boxes.
    expect(sandbox).toContain("allow-same-origin");
    expect(iframe.getAttribute("srcdoc")).toBe("<html><body>QC</body></html>");
  });

  it("says how much of a truncated file is on screen", () => {
    mocks.state.artifacts = [table];
    previewFor({
      kind: "table",
      columns: ["cluster", "gene"],
      rows: [["0", "CD3D"]],
      truncated: true,
      total_size: 1430624,
      lines_shown: 51,
    });

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview cluster_markers.csv"));

    expect(
      screen.getByText(/Showing the first 51 lines of a file that is 1.4 MB/)
    ).toBeTruthy();
  });

  it("names the total when the whole file was counted", () => {
    mocks.state.artifacts = [table];
    previewFor({
      kind: "table",
      columns: ["cluster", "gene"],
      rows: [["0", "CD3D"]],
      truncated: true,
      lines_shown: 51,
      total_lines: 18554,
    });

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview cluster_markers.csv"));

    expect(screen.getByText(/18554 lines in total/)).toBeTruthy();
  });

  it("shows no truncation notice for a file that fit", () => {
    mocks.state.artifacts = [table];
    previewFor({ kind: "table", columns: ["a"], rows: [["1"]] });

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview cluster_markers.csv"));

    expect(screen.queryByText(/Showing the first/)).toBeNull();
  });

  it("shows a loading state while the head is in flight", () => {
    mocks.state.artifacts = [table];
    showPreview({ status: "loading" });

    const { container } = render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview cluster_markers.csv"));

    expect(container.querySelector(".animate-spin")).toBeTruthy();
    // The overlay is up and names the file while it waits — once in the row,
    // once in the overlay header.
    expect(screen.getAllByText("cluster_markers.csv")).toHaveLength(2);
  });

  it("shows a failed preview without breaking the panel", () => {
    mocks.state.artifacts = [table];
    showPreview({ status: "error", message: "Preview request failed (500)" });

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview cluster_markers.csv"));

    expect(screen.getByText("Preview request failed (500)")).toBeTruthy();

    // Closing it leaves the list intact and clickable again.
    fireEvent.click(screen.getByLabelText("Close preview"));
    expect(screen.getByText("cluster_markers.csv")).toBeTruthy();
    expect(mocks.previewCalls).toEqual(["cluster_markers.csv"]);
  });

  it("reports a file the agent refused as binary", () => {
    mocks.state.artifacts = [table];
    previewFor({
      previewable: false,
      reason: "binary",
      kind: "table",
      columns: undefined,
      rows: undefined,
    });

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Preview cluster_markers.csv"));

    expect(screen.getByText(/This file is binary/)).toBeTruthy();
  });

  it("leaves a binary row inert and says why, instead of doing nothing", () => {
    mocks.state.artifacts = [qs2];

    render(<ArtifactPanel sessionId="s1" />);

    expect(screen.queryByTitle("Preview seurat_object.qs2")).toBeNull();
    expect(
      screen.getByTitle("seurat_object.qs2 — no preview for this file type")
    ).toBeTruthy();
    // It is not a dead button — the row is still there, with its download.
    expect(screen.getByTitle("Download seurat_object.qs2")).toBeTruthy();
    expect(mocks.previewCalls).toEqual([]);
  });

  it("agrees with the agent about which kinds are previewable", () => {
    // The panel's affordance is a mirror of `_PREVIEWABLE_KINDS` in
    // session_server.py — a kind on one side only would offer a preview the
    // agent refuses, or hide one it would serve.
    expect([...PREVIEWABLE_KINDS].sort()).toEqual([
      "data",
      "log",
      "markdown",
      "report",
      "table",
    ]);
  });
});
