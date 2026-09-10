"use client";

import { useEffect, useState } from "react";
import {
  Boxes,
  ChevronRight,
  Database,
  Download,
  FileJson,
  FileText,
  Image as ImageIcon,
  RefreshCw,
  ScrollText,
  Table,
} from "lucide-react";
import {
  useArtifacts,
  type Artifact,
  type ArtifactKind,
} from "@/hooks/use-artifacts";
import { Spinner } from "@/components/ui/spinner";

const KIND_ICONS: Record<ArtifactKind, typeof ImageIcon> = {
  plot: ImageIcon,
  table: Table,
  object: Boxes,
  report: FileText,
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
  { key: "reports", label: "Reports & data", kinds: ["report", "data"] },
  {
    key: "files",
    label: "Session files",
    kinds: ["log", "internal"],
    collapsed: true,
  },
];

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

function ArtifactRow({ artifact }: { artifact: Artifact }) {
  const Icon = KIND_ICONS[artifact.kind];
  return (
    <div className="flex items-center gap-2 rounded-md px-2 py-1.5 tabular-nums hover:bg-stone-100 dark:hover:bg-stone-800">
      <Icon className="w-3.5 h-3.5 shrink-0 text-stone-400 dark:text-stone-500" />
      <span
        className="min-w-0 flex-1 truncate text-xs text-stone-600 dark:text-stone-400"
        title={artifact.rel_path}
      >
        {artifact.name}
      </span>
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

/** Local overlay — the chat layout's report viewer is an iframe for HTML. */
function PreviewOverlay({
  artifact,
  onClose,
}: {
  artifact: Artifact;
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
          <button
            onClick={onClose}
            className="rounded-md px-2 py-1 text-sm text-stone-500 hover:bg-stone-100 dark:hover:bg-stone-800"
            aria-label="Close preview"
          >
            ✕
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto bg-stone-50 p-2 dark:bg-stone-950">
          <img src={artifact.url} alt={artifact.name} className="mx-auto" />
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
          <div className="flex justify-center py-10">
            <Spinner size="md" />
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
        <PreviewOverlay artifact={preview} onClose={() => setPreview(null)} />
      )}
    </div>
  );
}
