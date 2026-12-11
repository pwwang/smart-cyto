"use client";

import { createContext, useContext, type ReactNode } from "react";
import { useSessions, type SessionData } from "./use-sessions";

interface SessionContextValue {
  sessions: SessionData[];
  archivedSessions: SessionData[];
  currentSessionId: string | null;
  isLoading: boolean;
  error: string | null;
  hasMoreSessions: boolean;
  createSession: () => Promise<string>;
  switchSession: (threadId: string) => void;
  deleteSession: (threadId: string) => Promise<void>;
  renameSession: (threadId: string, name: string) => Promise<void>;
  archiveSession: (threadId: string) => Promise<void>;
  unarchiveSession: (threadId: string) => Promise<void>;
  loadArchivedSessions: () => Promise<void>;
  refreshSessions: () => Promise<void>;
  loadMoreSessions: (offset: number) => Promise<{
    page: SessionData[];
    hasMore: boolean;
  }>;
}

const SessionContext = createContext<SessionContextValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const sessions = useSessions();
  return (
    <SessionContext.Provider value={sessions}>
      {children}
    </SessionContext.Provider>
  );
}

export function useSessionContext(): SessionContextValue {
  const ctx = useContext(SessionContext);
  if (!ctx) {
    throw new Error("useSessionContext must be used within a SessionProvider");
  }
  return ctx;
}

// Re-export for convenience
export type { SessionData };
