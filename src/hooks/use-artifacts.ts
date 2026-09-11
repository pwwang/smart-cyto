"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type ArtifactKind =
  | "plot"
  | "table"
  | "object"
  | "report"
  | "markdown"
  | "data"
  | "log"
  | "internal";

/**
 * The kinds the preview endpoint will serve (it refuses the rest without
 * reading them). Mirrored here so a row can offer a preview affordance
 * without asking the server first — the server still has the last word, and
 * an opened row that turns out to be binary says so in the overlay.
 */
export const PREVIEWABLE_KINDS: ReadonlySet<ArtifactKind> = new Set([
  "table",
  "report",
  "markdown",
  "data",
  "log",
]);

export interface Artifact {
  name: string;
  rel_path: string;
  url: string;
  kind: ArtifactKind;
  ext: string;
  size: number;
  mtime: string;
}

/** Poll cadence while a session is open — same as the sidebar's title poll. */
const POLL_INTERVAL = 5000;

/**
 * Merge a poll into the list already on screen, keeping anything the response
 * dropped. The agent rewrites its object file mid-run and a poll can land
 * while a writer has truncated it (or while the directory is briefly
 * unreadable), so a shrunken response must never blank the panel.
 * ponytail: the union is monotonic — a genuinely deleted file lingers until
 * the session changes. Diff by mtime if that ever matters.
 */
export function mergeArtifacts(prev: Artifact[], next: Artifact[]): Artifact[] {
  const seen = new Set(next.map((a) => a.rel_path));
  return [...next, ...prev.filter((a) => !seen.has(a.rel_path))];
}

export interface UseArtifactsReturn {
  artifacts: Artifact[];
  isLoading: boolean;
  error: string | null;
  refresh: () => void;
}

export function useArtifacts(sessionId: string | null): UseArtifactsReturn {
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);

  // Which session the list on screen belongs to. A different id starts a new
  // list rather than merging the previous session's files into it.
  const loadedSessionRef = useRef<string | null>(null);

  useEffect(() => {
    if (loadedSessionRef.current !== sessionId) {
      loadedSessionRef.current = sessionId;
      setArtifacts([]);
      setError(null);
    }
    if (!sessionId) {
      setIsLoading(false);
      return;
    }

    // Guards every state write below: a session switch or unmount flips this,
    // so a response that arrives late can't repopulate the panel.
    let cancelled = false;
    const session = sessionId;

    async function load() {
      try {
        const res = await fetch(
          `/api/artifacts/${encodeURIComponent(session)}`
        );
        if (cancelled) return;
        if (!res.ok) throw new Error(`Artifacts request failed (${res.status})`);
        const next = (await res.json()) as Artifact[];
        if (cancelled) return;
        setArtifacts((prev) => mergeArtifacts(prev, next));
        setError(null);
      } catch (err) {
        if (cancelled) return;
        // Keep whatever is on screen — a failed poll is not a reason to blank
        // the panel; the interval will try again.
        setError(
          err instanceof Error ? err.message : "Failed to load artifacts"
        );
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    }

    setIsLoading(true);
    load();
    const interval = setInterval(load, POLL_INTERVAL);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [sessionId, refreshToken]);

  const refresh = useCallback(() => setRefreshToken((n) => n + 1), []);

  return { artifacts, isLoading, error, refresh };
}
