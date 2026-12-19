"use client";

import { useEffect, useState } from "react";
import { Streamdown } from "streamdown";
import {
  Boxes,
  ChevronRight,
  Database,
  Download,
  EyeOff,
  FileJson,
  FileText,
  Image as ImageIcon,
  RefreshCw,
  ScrollText,
  Table,
} from "lucide-react";
import {
  PREVIEWABLE_KINDS,
  useArtifacts,
  type Artifact,
  type ArtifactKind,
} from "@/hooks/use-artifacts";
import {
  useArtifactPreview,
  type ArtifactPreview,
} from "@/hooks/use-artifact-preview";
import { Spinner } from "@/components/ui/spinner";

const KIND_ICONS: Record<ArtifactKind, typeof ImageIcon> = {
  plot: ImageIcon,
  table: Table,
  object: Boxes,
  report: FileText,
  markdown: FileText,
  data: FileJson,
  log: ScrollText,
  internal: Database,
};

const GROUPS: Array<{
  key: string;
  label: string;
  kinds: ArtifactKind[];
  collapsed?: boolean;
}> = [
  { key: "plots", label: "Plots", kinds: ["plot"] },
  { key: "tables", label: "Tables", kinds: ["table"] },
  { key: "objects", label: "Objects", kinds: ["object"] },
  {
    key: "reports",
    label: "Reports & data",
    kinds: ["report", "markdown", "data"],
  },
  {
    key: "files",
    label: "Session files",
    kinds: ["log", "internal"],
    collapsed: true,
  },
];

/** Plots render from their URL; everything else opens the text overlay. */
function isPreviewable(artifact: Artifact): boolean {
  return artifact.kind === "plot" || PREVIEWABLE_KINDS.has(artifact.kind);
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[unit]}`;
}

function relativeTime(iso: string): string {
  const seconds = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

function DownloadLink({ artifact }: { artifact: Artifact }) {
  return (
    <a
      href={artifact.url}
      download={artifact.name}
      title={`Download ${artifact.name}`}
      className="shrink-0 rounded p-0.5 text-stone-400 hover:bg-stone-200 hover:text-stone-600 dark:hover:bg-stone-700 dark:hover:text-stone-300"
    >
      <Download className="w-3 h-3" />
    </a>
  );
}

function ArtifactRow({
  artifact,
  onOpen,
}: {
  artifact: Artifact;
  onOpen: (() => void) | null;
}) {
  const Icon = KIND_ICONS[artifact.kind];
  return (
    <div className="flex items-center gap-2 rounded-md px-2 py-1.5 tabular-nums hover:bg-stone-100 dark:hover:bg-stone-800">
      <Icon className="w-3.5 h-3.5 shrink-0 text-stone-400 dark:text-stone-500" />
      {onOpen ? (
        <button
          onClick={onOpen}
          title={`Preview ${artifact.name}`}
          className="min-w-0 flex-1 truncate text-left text-xs text-stone-600 hover:text-stone-900 hover:underline dark:text-stone-400 dark:hover:text-stone-100"
        >
          {artifact.name}
        </button>
      ) : (
        // Not a dead click target: the row stays inert and *says* why, rather
        // than looking clickable and silently doing nothing.
        <span
          className="min-w-0 flex-1 truncate text-xs text-stone-400 dark:text-stone-500"
          title={`${artifact.rel_path} — no preview for this file type`}
        >
          {artifact.name}
        </span>
      )}
      {!onOpen && (
        <EyeOff
          aria-hidden
          className="w-3 h-3 shrink-0 text-stone-300 dark:text-stone-600"
        />
      )}
      <span className="shrink-0 text-[10px] text-stone-400 dark:text-stone-500">
        {formatSize(artifact.size)}
      </span>
      <span className="shrink-0 text-[10px] text-stone-400 dark:text-stone-500">
        {relativeTime(artifact.mtime)}
      </span>
      <DownloadLink artifact={artifact} />
    </div>
  );
}

function PlotTile({
  artifact,
  onOpen,
}: {
  artifact: Artifact;
  onOpen: () => void;
}) {
  return (
    <div className="overflow-hidden rounded-md border border-[var(--border)] bg-white dark:bg-stone-900">
      <button
        onClick={onOpen}
        className="block w-full cursor-zoom-in"
        title={`Enlarge ${artifact.name}`}
      >
        <img
          src={artifact.url}
          alt={artifact.name}
          loading="lazy"
          className="h-24 w-full bg-stone-50 object-contain dark:bg-stone-950"
        />
      </button>
      <div className="px-1.5 py-1">
        <p
          className="truncate text-[11px] text-stone-600 dark:text-stone-400"
          title={artifact.rel_path}
        >
          {artifact.name}
        </p>
        <div className="flex items-center justify-between text-[10px] tabular-nums text-stone-400 dark:text-stone-500">
          <span>{formatSize(artifact.size)}</span>
          <span className="flex items-center gap-1">
            {relativeTime(artifact.mtime)}
            <DownloadLink artifact={artifact} />
          </span>
        </div>
      </div>
    </div>
  );
}

function TablePreview({ preview }: { preview: ArtifactPreview }) {
  const columns = preview.columns ?? [];
  const rows = preview.rows ?? [];
  return (
    <table className="w-full border-collapse text-sm tabular-nums">
      <thead>
        <tr>
          {columns.map((column, i) => (
            <th
              key={i}
              className="sticky top-0 border-b border-[var(--border)] bg-stone-100 px-2 py-1 text-left font-semibold text-stone-600 dark:bg-stone-800 dark:text-stone-300"
            >
              {column}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, r) => (
          <tr
            key={r}
            className="odd:bg-white even:bg-stone-50 dark:odd:bg-stone-900 dark:even:bg-stone-950"
          >
            {row.map((cell, c) => (
              <td
                key={c}
                className="border-b border-[var(--border)] px-2 py-0.5 whitespace-nowrap text-stone-600 dark:text-stone-400"
              >
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ReportPreview({ text, name }: { text: string; name: string }) {
  const [loaded, setLoaded] = useState(false);
  return (
    <div className="grid h-[70vh] w-full">
      {!loaded && (
        <div
          data-testid="preview-iframe-skeleton"
          role="status"
          aria-label="Loading report"
          className="col-start-1 row-start-1 h-full w-full animate-pulse rounded-lg bg-stone-200 dark:bg-stone-700"
        />
      )}
      <iframe
        title={`Preview of ${name}`}
        srcDoc={text}
        sandbox="allow-same-origin"
        onLoad={() => setLoaded(true)}
        className={`col-start-1 row-start-1 h-full w-full border-0 bg-white transition-opacity ${
          loaded ? "opacity-100" : "opacity-0"
        }`}
      />
    </div>
  );
}

function PreviewImage({ src, alt }: { src: string; alt: string }) {
  const [status, setStatus] = useState<"loading" | "loaded" | "error">("loading");
  if (status === "error") {
    return (
      <p className="p-4 text-center text-sm text-stone-500 dark:text-stone-400">
        {alt} — Figure unavailable
      </p>
    );
  }
  return (
    <div className="mx-auto grid w-full max-w-3xl">
      {status === "loading" && (
        <div
          data-testid="preview-image-skeleton"
          role="status"
          aria-label="Loading figure"
          className="col-start-1 row-start-1 aspect-[4/3] w-full animate-pulse rounded-lg bg-stone-200 dark:bg-stone-700"
        />
      )}
      <img
        src={src}
        alt={alt}
        onLoad={() => setStatus("loaded")}
        onError={() => setStatus("error")}
        className={`col-start-1 row-start-1 mx-auto h-auto max-w-full self-start ${
          status === "loaded"
            ? "opacity-100 transition-opacity"
            : "opacity-0"
        }`}
      />
    </div>
  );
}

/** The overlay body once the head has arrived — one renderer per kind. */
function PreviewBody({
  preview,
  name,
}: {
  preview: ArtifactPreview;
  name: string;
}) {
  if (!preview.previewable) {
    // Reachable for a row the panel offered optimistically (or a `.csv` that
    // turned out to be binary): say so, never render an empty box.
    return (
      <p className="p-4 text-sm text-stone-500 dark:text-stone-400">
        {preview.reason === "binary"
          ? "This file is binary — there is nothing to show as text. Use Download to inspect it."
          : "No preview for this file type. Use Download to inspect it."}
      </p>
    );
  }
  switch (preview.kind) {
    case "table":
      return <TablePreview preview={preview} />;
    case "markdown":
      return (
        <div className="p-4 text-sm text-stone-700 dark:text-stone-300">
          <Streamdown>{preview.text ?? ""}</Streamdown>
        </div>
      );
    case "report":
      // The report's own HTML, sandboxed: no scripts, no forms, no top-level
      // navigation. `allow-same-origin` is required, not optional — a report
      // embeds its figures as `/resource/...` URLs, and `sandbox=""` gives the
      // frame an opaque origin, so every image request fails and the preview
      // renders as blank boxes. Granting same-origin keeps the frame on this
      // app's origin so the images resolve through the same cookie; it does
      // NOT grant `allow-scripts`, so the report still cannot execute.
      //
      // `srcDoc` rather than the /resource/ URL keeps the preview honest about
      // the byte cap — what is shown is the head that was read, and the notice
      // above says so.
      //
      // A viewport height, not `h-full`: the overlay is sized by its content
      // (up to `max-h-[85vh]`), so a percentage height here has nothing
      // definite to resolve against and collapses to nothing.
      return <ReportPreview text={preview.text ?? ""} name={name} />;
    default:
      return (
        <pre className="p-4 font-mono text-xs leading-relaxed break-words whitespace-pre-wrap text-stone-700 dark:text-stone-300">
          {preview.text}
        </pre>
      );
  }
}

/**
 * Fetches the head for a text-kind artifact — the one place a preview is
 * requested, and it only mounts when a row is opened.
 */
function TextPreview({
  sessionId,
  artifact,
}: {
  sessionId: string | null;
  artifact: Artifact;
}) {
  const state = useArtifactPreview(sessionId, artifact.rel_path);

  if (state.status === "loading") {
    return (
      <div className="flex flex-1 items-center justify-center">
        <Spinner size="md" />
      </div>
    );
  }
  if (state.status === "error") {
    return (
      <p className="p-4 text-sm text-red-500 dark:text-red-400">
        {state.message}
      </p>
    );
  }

  const { preview } = state;
  return (
    <>
      {preview.truncated && (
        <p className="shrink-0 border-b border-[var(--border)] bg-amber-50 px-4 py-1.5 text-[11px] text-amber-700 dark:bg-amber-950/40 dark:text-amber-500">
          Showing the first {preview.lines_shown} lines of a file that is{" "}
          {formatSize(preview.total_size)}
          {preview.total_lines != null
            ? ` (${preview.total_lines} lines in total).`
            : " — download it to see the rest."}
        </p>
      )}
      <div className="min-h-0 flex-1 overflow-auto p-4">
        <PreviewBody preview={preview} name={artifact.name} />
      </div>
    </>
  );
}

/**
 * Local overlay, hosting every kind: plots render from their URL, tables and
 * markdown and logs render from a preview fetched on open. The panel is only
 * 320px wide, so the text kinds belong here rather than inline in a row.
 */
function PreviewOverlay({
  artifact,
  sessionId,
  onClose,
}: {
  artifact: Artifact;
  sessionId: string | null;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-6"
      onClick={onClose}
    >
      <div
        className="flex max-h-[85vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-[var(--border)] bg-white shadow-2xl dark:bg-stone-900"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-2">
          <span className="truncate text-sm font-semibold text-stone-700 dark:text-stone-300">
            {artifact.rel_path}
          </span>
          <span className="flex shrink-0 items-center gap-2">
            <span className="text-[11px] tabular-nums text-stone-400 dark:text-stone-500">
              {formatSize(artifact.size)}
            </span>
            <DownloadLink artifact={artifact} />
            <button
              onClick={onClose}
              className="rounded-md px-2 py-1 text-sm text-stone-500 hover:bg-stone-100 dark:hover:bg-stone-800"
              aria-label="Close preview"
            >
              ✕
            </button>
          </span>
        </div>
        <div className="flex min-h-0 flex-1 flex-col bg-stone-50 dark:bg-stone-950">
          {artifact.kind === "plot" ? (
            <div className="min-h-0 flex-1 overflow-auto p-2">
              <PreviewImage src={artifact.url} alt={artifact.name} />
            </div>
          ) : (
            <TextPreview sessionId={sessionId} artifact={artifact} />
          )}
        </div>
      </div>
    </div>
  );
}

export function ArtifactPanel({ sessionId }: { sessionId: string | null }) {
  const { artifacts, isLoading, error, refresh } = useArtifacts(sessionId);
  const [preview, setPreview] = useState<Artifact | null>(null);
  const [showFiles, setShowFiles] = useState(false);

  const groups = GROUPS.map((group) => ({
    ...group,
    items: artifacts.filter((a) => group.kinds.includes(a.kind)),
  })).filter((group) => group.items.length > 0);

  return (
    <div className="flex h-full flex-col">
      {/* Header — the panel title lives in the layout's right sidebar. */}
      <div className="flex shrink-0 items-center justify-end gap-1.5 px-3 py-2">
        <span
          className="text-[10px] tabular-nums text-stone-400 dark:text-stone-500"
          title="Artifacts"
        >
          {artifacts.length}
        </span>
        <button
          onClick={refresh}
          title="Refresh artifacts"
          className="rounded p-1 text-stone-500 hover:bg-stone-200 dark:text-stone-400 dark:hover:bg-stone-700"
        >
          <RefreshCw className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* An error keeps the list below it — never blanks the panel. */}
      {error && (
        <p className="shrink-0 px-4 pb-2 text-[11px] text-red-500 dark:text-red-400">
          {error}
        </p>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-4">
        {isLoading && artifacts.length === 0 ? (
          <div
            data-testid="artifact-skeleton"
            role="status"
            aria-label="Loading artifacts"
            className="space-y-3"
          >
            {Array.from({ length: 6 }).map((_, i) => (
              <div
                key={i}
                aria-hidden
                className="flex items-center gap-2 px-2 py-1.5"
              >
                <span className="w-3 h-3 shrink-0 animate-pulse rounded bg-stone-200 dark:bg-stone-700" />
                <span className="h-3 flex-1 animate-pulse rounded bg-stone-200 dark:bg-stone-700" />
                <span className="w-10 h-2 shrink-0 animate-pulse rounded bg-stone-200 dark:bg-stone-700" />
              </div>
            ))}
          </div>
        ) : artifacts.length === 0 ? (
          <p className="px-1 py-6 text-xs leading-relaxed text-stone-400 italic dark:text-stone-500">
            No artifacts yet — they appear here as the agent works.
          </p>
        ) : (
          <div className="space-y-3">
            {groups.map((group) => {
              const collapsed = group.collapsed && !showFiles;
              return (
                <div key={group.key}>
                  {group.collapsed ? (
                    <button
                      onClick={() => setShowFiles(!showFiles)}
                      className="flex w-full items-center gap-1.5 px-1 py-1.5 text-xs font-semibold uppercase tracking-wider text-stone-500 hover:text-stone-700 dark:text-stone-400 dark:hover:text-stone-200"
                    >
                      <ChevronRight
                        className={`w-3 h-3 transition-transform ${collapsed ? "" : "rotate-90"}`}
                      />
                      {group.label}
                      <span className="ml-auto text-[10px] font-normal tabular-nums text-stone-400 dark:text-stone-500">
                        {group.items.length}
                      </span>
                    </button>
                  ) : (
                    <div className="flex items-center px-1 py-1.5">
                      <span className="text-xs font-semibold uppercase tracking-wider text-stone-500 dark:text-stone-400">
                        {group.label}
                      </span>
                    </div>
                  )}

                  {collapsed ? null : group.key === "plots" ? (
                    <div className="grid grid-cols-2 gap-2">
                      {group.items.map((artifact) => (
                        <PlotTile
                          key={artifact.rel_path}
                          artifact={artifact}
                          onOpen={() => setPreview(artifact)}
                        />
                      ))}
                    </div>
                  ) : (
                    <div className="space-y-0.5">
                      {group.items.map((artifact) => (
                        <ArtifactRow
                          key={artifact.rel_path}
                          artifact={artifact}
                          onOpen={
                            isPreviewable(artifact)
                              ? () => setPreview(artifact)
                              : null
                          }
                        />
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {preview && (
        <PreviewOverlay
          artifact={preview}
          sessionId={sessionId}
          onClose={() => setPreview(null)}
        />
      )}
    </div>
  );
}
