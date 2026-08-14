"use client";

import { useState, useEffect, useCallback, useRef } from "react";

export interface SessionData {
  thread_id: string;
  name: string | null;
  created_at: string;
  updated_at: string;
}

interface UseSessionsReturn {
  sessions: SessionData[];
  currentSessionId: string | null;
  isLoading: boolean;
  error: string | null;
  createSession: () => Promise<string>;
  switchSession: (threadId: string) => void;
  deleteSession: (threadId: string) => Promise<void>;
  renameSession: (threadId: string, name: string) => Promise<void>;
  refreshSessions: () => Promise<void>;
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

export function useSessions(): UseSessionsReturn {
  const [sessions, setSessions] = useState<SessionData[]>([]);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const initialised = useRef(false);
  const currentSessionRef = useRef<string | null>(null);

  // Keep the ref in sync so stale callbacks (e.g. refreshSessions) can still
  // read the latest currentSessionId.
  useEffect(() => {
    currentSessionRef.current = currentSessionId;
  }, [currentSessionId]);

  const refreshSessions = useCallback(async () => {
    try {
      const res = await fetch("/api/sessions?limit=50");
      if (!res.ok) throw new Error("Failed to fetch sessions");
      const rawData = await res.json();
      setSessions(filterNonEmpty(rawData));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load sessions");
    }
  }, []);

  // Filter out threads that have never had a run (created_at === updated_at).
  // These are empty threads created by clicking "+" but never used.
  // Preserves the current session even if empty (e.g., when reused).
  function filterNonEmpty(sessions: SessionData[]): SessionData[] {
    const keep = currentSessionRef.current;
    return sessions.filter(
      (s) => s.created_at !== s.updated_at || s.thread_id === keep
    );
  }

  // On mount: fetch sessions and select the most recent non-empty one.
  // We do NOT auto-create sessions — the user must click "+" to start.
  useEffect(() => {
    if (initialised.current) return;
    initialised.current = true;

    async function init() {
      setIsLoading(true);
      try {
        const res = await fetch("/api/sessions?limit=50");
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
        // non-empty session when the persisted one no longer exists.
        const data = rawData.filter(
          (s) =>
            s.created_at !== s.updated_at || s.thread_id === persisted
        );
        const selectedId =
          persisted && rawData.some((s) => s.thread_id === persisted)
            ? persisted
            : (data[0]?.thread_id ?? null);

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

  const createSession = useCallback(async () => {
    // Check if the most recently created session is empty — if so, reuse
    // it instead of creating another one. An empty session is one where
    // created_at === updated_at (thread was created but never had messages).
    // We fetch a batch (not limit=1) because the sort is by updated_at, and
    // the latest-by-created_at session might not be the latest-by-updated_at.
    try {
      const check = await fetch("/api/sessions?limit=20");
      if (check.ok) {
        const list: SessionData[] = await check.json();
        if (list.length > 0) {
          // Find the session with the most recent created_at
          const latest = list.reduce((a, b) =>
            a.created_at > b.created_at ? a : b
          );
          if (latest.created_at === latest.updated_at) {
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
      setSessions((prev) =>
        prev.map((s) => (s.thread_id === threadId ? { ...s, name } : s))
      );
    },
    []
  );

  return {
    sessions,
    currentSessionId,
    isLoading,
    error,
    createSession,
    switchSession,
    deleteSession,
    renameSession,
    refreshSessions,
  };
}
