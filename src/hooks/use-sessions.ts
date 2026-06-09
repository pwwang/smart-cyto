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

export function useSessions(): UseSessionsReturn {
  const [sessions, setSessions] = useState<SessionData[]>([]);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const initialised = useRef(false);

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
  function filterNonEmpty(sessions: SessionData[]): SessionData[] {
    return sessions.filter((s) => s.created_at !== s.updated_at);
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
        const rawData = await res.json();
        const data = filterNonEmpty(rawData);

        if (data.length > 0) {
          setSessions(data);
          setCurrentSessionId(data[0].thread_id);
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
    const res = await fetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    if (!res.ok) throw new Error("Failed to create session");
    const newSession = await res.json();
    setSessions((prev) => [newSession, ...prev]);
    setCurrentSessionId(newSession.thread_id);
    return newSession.thread_id;
  }, []);

  const switchSession = useCallback((threadId: string) => {
    setCurrentSessionId(threadId);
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
          } else {
            // No sessions left — show empty state, user clicks "+" to start
            setCurrentSessionId(null);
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
