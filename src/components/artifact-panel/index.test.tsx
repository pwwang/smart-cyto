import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { ArtifactPanel, formatSize } from "./index";
import type { Artifact } from "@/hooks/use-artifacts";

// The panel renders whatever the hook reports; stub it per test so the
// grouping, formatting and state branches are asserted directly.
const mocks = vi.hoisted(() => ({
  state: {
    artifacts: [] as Artifact[],
    isLoading: false,
    error: null as string | null,
    refresh: vi.fn(),
  },
}));

vi.mock("@/hooks/use-artifacts", () => ({
  useArtifacts: () => mocks.state,
}));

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

  it("shows a spinner while the first load is in flight", () => {
    mocks.state.isLoading = true;

    const { container } = render(<ArtifactPanel sessionId="s1" />);

    expect(container.querySelector(".animate-spin")).toBeTruthy();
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

  it("refreshes on demand", () => {
    mocks.state.artifacts = [artifact({ name: "8.png" })];

    render(<ArtifactPanel sessionId="s1" />);
    fireEvent.click(screen.getByTitle("Refresh artifacts"));

    expect(mocks.state.refresh).toHaveBeenCalledTimes(1);
  });
});
