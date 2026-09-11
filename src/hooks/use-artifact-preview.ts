"use client";

import { useEffect, useState } from "react";

/**
 * The agent's answer for one artifact's head (see `session_server.py`).
 * `text` carries markdown/JSON/log/report; `rows`/`columns` carry a table.
 */
export interface ArtifactPreview {
  previewable: boolean;
  kind: string;
  rel_path: string;
  /** Same value as `total_size` — the binary branch names it `size`. */
  size: number;
  total_size: number;
  mime: string | null;
  truncated: boolean;
  bytes_read: number;
  lines_shown: number;
  /** Present only when the whole file was read and the lines counted. */
  total_lines?: number;
  reason?: "binary" | "unsupported";
  text?: string;
  columns?: string[];
  rows?: string[][];
}

export type ArtifactPreviewState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; preview: ArtifactPreview };

/**
 * Fetch one artifact's preview — **on demand only**.
 *
 * The panel's 5 s listing poll never comes through here: a preview is
 * requested when a row is opened and nothing else, so a session with fifty
 * artifacts costs one request, not fifty. The caller unmounts (or changes
 * `relPath`) to abort — a response that lands after that is dropped.
 */
export function useArtifactPreview(
  sessionId: string | null,
  relPath: string
): ArtifactPreviewState {
  const [state, setState] = useState<ArtifactPreviewState>({
    status: "loading",
  });

  useEffect(() => {
    if (!sessionId) return;
    let cancelled = false;
    setState({ status: "loading" });

    async function load() {
      try {
        const res = await fetch(
          `/api/artifacts/${encodeURIComponent(sessionId as string)}/preview` +
            `?path=${encodeURIComponent(relPath)}`
        );
        if (cancelled) return;
        if (!res.ok) {
          throw new Error(`Preview request failed (${res.status})`);
        }
        const preview = (await res.json()) as ArtifactPreview;
        if (cancelled) return;
        setState({ status: "ready", preview });
      } catch (err) {
        if (cancelled) return;
        setState({
          status: "error",
          message:
            err instanceof Error ? err.message : "Failed to load preview",
        });
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [sessionId, relPath]);

  return state;
}
