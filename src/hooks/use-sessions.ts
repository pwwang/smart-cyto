"use client";

import { useState, useEffect, useCallback, useRef } from "react";

export interface SessionData {
  thread_id: string;
  name: string | null;
  created_at: string;
  updated_at: string;
  /** The session has files on disk (see the agent's `/sessions` listing). */
  has_files?: boolean;
  /** Its platform thread still exists, i.e. a transcript can be loaded. */
  thread_exists?: boolean;
  /** Archived sessions are listed separately and not in the active sidebar. */
  archived?: boolean;
}

interface UseSessionsReturn {
  sessions: SessionData[];
  /** Archived rows, shown in the collapsed section below the active list. */
  archivedSessions: SessionData[];
  currentSessionId: string | null;
  isLoading: boolean;
  error: string | null;
  /** The server holds more sessions than the 30 preloaded for the sidebar. */
  hasMoreSessions: boolean;
  createSession: () => Promise<string>;
  switchSession: (threadId: string) => void;
  deleteSession: (threadId: string) => Promise<void>;
  renameSession: (threadId: string, name: string) => Promise<void>;
  archiveSession: (threadId: string) => Promise<void>;
  unarchiveSession: (threadId: string) => Promise<void>;
  /** Fetch the archived rows once, on first expand of the archived section. */
  loadArchivedSessions: () => Promise<void>;
  refreshSessions: () => Promise<void>;
  /** Fetch one page (server order) for the popup; `hasMore` = page was full. */
  loadMoreSessions: (offset: number) => Promise<{
    page: SessionData[];
    hasMore: boolean;
  }>;
}

// Persist the selected session across page reloads. Without this, a reload
// always jumps to the most-recently-updated session, not the one the user
// was viewing.
const STORAGE_KEY = "smart-cyto:current-session";

function persistSessionId(threadId: string | null) {
  try {
    if (threadId) localStorage.setItem(STORAGE_KEY, threadId);
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    // localStorage unavailable — selection just won't survive reloads
  }
}

// A session with nothing to show — no transcript (its thread is gone, or it
// never had a run) and nothing on disk — is hidden from the sidebar.
//
// `created_at === updated_at` on its own is not that signal: `updated_at` is
// only bumped by this app's request path, so a session driven straight
// through the platform API keeps the two equal while its transcript and
// artifacts pile up. The server's `has_files` is what settles it, and for
// rows that carry neither flag the old rule applies unchanged.
function isHidden(s: SessionData): boolean {
  return (
    !s.has_files &&
    (s.thread_exists === false || s.created_at === s.updated_at)
  );
}

// The sessions worth showing, keeping `keep` (the currently-selected one)
// even when it is hidden — it is what the pane is showing.
export function visibleSessions(
  sessions: SessionData[],
  keep: string | null
): SessionData[] {
  return sessions.filter((s) => s.thread_id === keep || !isHidden(s));
}

// Append `more` after `base` in order, dropping rows whose thread_id already
// appeared (in `base` or earlier in `more`).
export function mergeSessions(
  base: SessionData[],
  more: SessionData[]
): SessionData[] {
  const seen = new Set(base.map((s) => s.thread_id));
  const out = [...base];
  for (const s of more) {
    if (!seen.has(s.thread_id)) {
      seen.add(s.thread_id);
      out.push(s);
    }
  }
  return out;
}

// Fetch up to 31, keep 30: the 31st row (if any) is the continuation probe.
const PRELOAD_LIMIT = 31;
const PRELOAD_KEEP = 30;
const POPUP_PAGE = 50;

export function useSessions(): UseSessionsReturn {
  const [sessions, setSessions] = useState<SessionData[]>([]);
  const [archivedSessions, setArchivedSessions] = useState<SessionData[]>([]);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [hasMoreSessions, setHasMoreSessions] = useState(false);
  const initialised = useRef(false);
  const archivedLoaded = useRef(false);
  const currentSessionRef = useRef<string | null>(null);

  // Keep the ref in sync so stale callbacks (e.g. refreshSessions) can still
  // read the latest currentSessionId.
  useEffect(() => {
    currentSessionRef.current = currentSessionId;
  }, [currentSessionId]);

  // Archived rows are not part of the active sidebar. They are kept in their
  // own list so the section can show a count without expanding, and so the
  // popup's default result set never includes them.
  const splitArchived = useCallback((rows: SessionData[]) => {
    const archived = rows.filter((s) => s.archived);
    setArchivedSessions((prev) => mergeSessions(prev, archived));
    return rows.filter((s) => !s.archived);
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const res = await fetch(`/api/sessions?limit=${PRELOAD_LIMIT}`);
      if (!res.ok) throw new Error("Failed to fetch sessions");
      const rawData = (await res.json()) as SessionData[];
      const active = splitArchived(rawData);
      setSessions(
        visibleSessions(active.slice(0, PRELOAD_KEEP), currentSessionRef.current)
      );
      setHasMoreSessions(rawData.length > PRELOAD_KEEP);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load sessions");
    }
  }, [splitArchived]);

  // On mount: fetch sessions and select the most recent non-empty one.
  // We do NOT auto-create sessions — the user must click "+" to start.
  useEffect(() => {
    if (initialised.current) return;
    initialised.current = true;

    async function init() {
      setIsLoading(true);
      try {
        const res = await fetch(`/api/sessions?limit=${PRELOAD_LIMIT}`);
        if (!res.ok) throw new Error("Failed to fetch sessions");
        const rawData = (await res.json()) as SessionData[];
        let persisted: string | null = null;
        try {
          persisted = localStorage.getItem(STORAGE_KEY);
        } catch {
          // localStorage unavailable — fall through to most-recent session
        }
        // Restore the last-selected session across reloads (kept even if
        // empty, e.g. a freshly created one). Falls back to the most recent
        // session that still has a thread — auto-selecting one whose
        // transcript cannot be loaded lands the user on an empty pane. Only
        // when no visible session has a thread does the newest one win.
        // Archived rows are split out of the preloaded page; the mount-time
        // archived fetch below adds rows older than this window.
        // ponytail: still one page (limit=50) of archived rows; add a count
        // endpoint if a workspace ever archives more than that.
        const active = rawData.filter((s) => !s.archived);
        setArchivedSessions((prev) =>
          mergeSessions(prev, rawData.filter((s) => s.archived))
        );
        const kept = active.slice(0, PRELOAD_KEEP);
        const data = visibleSessions(kept, persisted);
        setHasMoreSessions(rawData.length > PRELOAD_KEEP);
        const selectedId =
          persisted && kept.some((s) => s.thread_id === persisted)
            ? persisted
            : (data.find((s) => s.thread_exists !== false)?.thread_id ??
              data[0]?.thread_id ??
              null);

        if (selectedId) {
          setSessions(data);
          setCurrentSessionId(selectedId);
          persistSessionId(selectedId);
        } else {
          setSessions([]);
          persistSessionId(null);
        }
        // No auto-create — user must click "+" to start
      } catch (err) {
        setError(
          err instanceof Error ? err.message : "Failed to load sessions"
        );
      } finally {
        setIsLoading(false);
      }
    }

    init();
  }, []);

  // Seed the collapsed "Archived (N)" section from the server's archived query
  // on mount: the preload window above is the 30 most recent *active* rows, so
  // a session archived long ago would otherwise be unreachable in the sidebar.
  // The section stays collapsed; expanding it still goes through
  // loadArchivedSessions(), which this seed makes a no-op once it succeeds.
  useEffect(() => {
    let cancelled = false;
    fetch("/api/sessions?archived=1&limit=50")
      .then((res) => (res.ok ? res.json() : []))
      .then((rows: SessionData[]) => {
        if (cancelled || !Array.isArray(rows)) return;
        const archived = rows.filter((s) => s.archived);
        if (archived.length === 0) return;
        archivedLoaded.current = true;
        setArchivedSessions((prev) => mergeSessions(prev, archived));
      })
      .catch(() => {
        // A failed seed just leaves the section hidden until it is opened.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const createSession = useCallback(async () => {
    // Check if the most recently created session is empty — if so, reuse
    // it instead of creating another one. An empty session is one where
    // created_at === updated_at (thread was created but never had messages)
    // AND has nothing on disk — a session with files is someone's work, not
    // a spare thread to hand out.
    // We fetch a batch (not limit=1) because the sort is by updated_at, and
    // the latest-by-created_at session might not be the latest-by-updated_at.
    try {
      const check = await fetch("/api/sessions?limit=20");
      if (check.ok) {
        const list: SessionData[] = (
          (await check.json()) as SessionData[]
        ).filter((s) => !s.archived);
        if (list.length > 0) {
          // Find the session with the most recent created_at
          const latest = list.reduce((a, b) =>
            a.created_at > b.created_at ? a : b
          );
          if (latest.created_at === latest.updated_at && !latest.has_files) {
            // Bump updated_at client-side so the sidebar shows "just now".
            // We deliberately do NOT touch the server thread — that would
            // change updated_at and break the "empty" signal for subsequent clicks.
            const reused = { ...latest, updated_at: new Date().toISOString() };
            setSessions((prev) => [
              reused,
              ...prev.filter((s) => s.thread_id !== latest.thread_id),
            ]);
            setCurrentSessionId(reused.thread_id);
            persistSessionId(reused.thread_id);
            return reused.thread_id;
          }
        }
      }
    } catch {
      // If the check fails, fall through to creating a new session
    }

    const res = await fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (!res.ok) throw new Error("Failed to create session");
    const newSession = await res.json();
    setSessions((prev) => [newSession, ...prev]);
    setCurrentSessionId(newSession.thread_id);
    persistSessionId(newSession.thread_id);
    return newSession.thread_id;
  }, []);

  const switchSession = useCallback((threadId: string) => {
    setCurrentSessionId(threadId);
    persistSessionId(threadId);
  }, []);

  const deleteSession = useCallback(
    async (threadId: string) => {
      const res = await fetch(`/api/sessions/${threadId}`, { method: "DELETE" });
      if (!res.ok) throw new Error("Failed to delete session");

      setArchivedSessions((prev) =>
        prev.filter((s) => s.thread_id !== threadId)
      );
      setSessions((prev) => {
        const next = prev.filter((s) => s.thread_id !== threadId);
        // If we deleted the current session, switch to the next available
        if (threadId === currentSessionId) {
          if (next.length > 0) {
            setCurrentSessionId(next[0].thread_id);
            persistSessionId(next[0].thread_id);
          } else {
            // No sessions left — show empty state, user clicks "+" to start
            setCurrentSessionId(null);
            persistSessionId(null);
          }
        }
        return next;
      });
    },
    [currentSessionId]
  );

  const renameSession = useCallback(
    async (threadId: string, name: string) => {
      const res = await fetch(`/api/sessions/${threadId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      if (!res.ok) throw new Error("Failed to rename session");
      const apply = (prev: SessionData[]) =>
        prev.map((s) => (s.thread_id === threadId ? { ...s, name } : s));
      setSessions(apply);
      setArchivedSessions(apply);
    },
    []
  );

  // Archiving is persisted and only moves the row between the two lists —
  // it must never close or switch the currently open session.
  const setArchived = useCallback(
    async (threadId: string, archived: boolean) => {
      const res = await fetch(`/api/sessions/${threadId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ archived }),
      });
      if (!res.ok) {
        throw new Error(
          archived ? "Failed to archive session" : "Failed to unarchive session"
        );
      }
      const row =
        sessions.find((s) => s.thread_id === threadId) ??
        archivedSessions.find((s) => s.thread_id === threadId);

      if (archived) {
        setSessions((prev) => prev.filter((s) => s.thread_id !== threadId));
        if (row) {
          setArchivedSessions((prev) =>
            mergeSessions(prev, [{ ...row, archived: true }])
          );
        }
      } else {
        setArchivedSessions((prev) =>
          prev.filter((s) => s.thread_id !== threadId)
        );
        if (row) {
          setSessions((prev) => {
            if (prev.some((s) => s.thread_id === threadId)) return prev;
            return [{ ...row, archived: false }, ...prev].sort((a, b) =>
              (b.updated_at || "").localeCompare(a.updated_at || "")
            );
          });
        }
      }
    },
    [sessions, archivedSessions]
  );

  const archiveSession = useCallback(
    (threadId: string) => setArchived(threadId, true),
    [setArchived]
  );
  const unarchiveSession = useCallback(
    (threadId: string) => setArchived(threadId, false),
    [setArchived]
  );

  const loadArchivedSessions = useCallback(async () => {
    if (archivedLoaded.current) return;
    const res = await fetch("/api/sessions?archived=1&limit=50");
    if (!res.ok) throw new Error("Failed to fetch archived sessions");
    const rows = (await res.json()) as SessionData[];
    archivedLoaded.current = true;
    setArchivedSessions(rows);
  }, []);

  // The popup pages through the rest of the server list. Returns the raw
  // page in server order — the popup owns merging/deduping into its display.
  // Archived rows are not part of the popup's default result set.
  const loadMoreSessions = useCallback(async (offset: number) => {
    const res = await fetch(`/api/sessions?limit=${POPUP_PAGE}&offset=${offset}`);
    if (!res.ok) throw new Error("Failed to fetch sessions");
    const raw = (await res.json()) as SessionData[];
    return {
      page: raw.filter((s) => !s.archived),
      hasMore: raw.length === POPUP_PAGE,
    };
  }, []);

  return {
    sessions,
    archivedSessions,
    currentSessionId,
    isLoading,
    error,
    hasMoreSessions,
    createSession,
    switchSession,
    deleteSession,
    renameSession,
    archiveSession,
    unarchiveSession,
    loadArchivedSessions,
    refreshSessions,
    loadMoreSessions,
  };
}
