"use client";

import { useState, useEffect, useRef } from "react";
import { X, Search } from "lucide-react";
import { useSessionContext, type SessionData } from "@/hooks/use-session-context";
import { visibleSessions, mergeSessions } from "@/hooks/use-sessions";
import { SessionRow } from "./session-row";

const PRELOADED = 50;

interface SessionPopupProps {
  onClose: () => void;
}

export function SessionPopup({ onClose }: SessionPopupProps) {
  const {
    sessions,
    currentSessionId,
    switchSession,
    deleteSession,
    renameSession,
    archiveSession,
    hasMoreSessions,
    loadMoreSessions,
  } = useSessionContext();
  const [search, setSearch] = useState("");
  const [extra, setExtra] = useState<SessionData[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);
  const [unloaded, setUnloaded] = useState(hasMoreSessions);
  const inputRef = useRef<HTMLInputElement>(null);

  // Focus search input on mount
  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  // Close on Escape
  useEffect(() => {
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onClose]);

  // Fetch the remainder of the server list, one page at a time, until
  // exhausted. A failure leaves `unloaded` true so the note below still
  // tells the user search only covers what is loaded.
  useEffect(() => {
    if (!hasMoreSessions) return;
    let cancelled = false;
    async function loadAll() {
      setLoadingMore(true);
      let offset = PRELOADED;
      try {
        while (!cancelled) {
          const { page, hasMore } = await loadMoreSessions(offset);
          if (cancelled) return;
          setExtra((prev) => mergeSessions(prev, page));
          offset += page.length;
          if (!hasMore) {
            setUnloaded(false);
            break;
          }
        }
      } catch {
        // Keep `unloaded` true.
      } finally {
        if (!cancelled) setLoadingMore(false);
      }
    }
    loadAll();
    return () => {
      cancelled = true;
    };
  }, [hasMoreSessions, loadMoreSessions]);

  const all = visibleSessions(mergeSessions(sessions, extra), currentSessionId);

  const filtered = search
    ? all.filter((s) =>
        (s.name || "").toLowerCase().includes(search.toLowerCase())
      )
    : all;

  function handleSelect(threadId: string) {
    switchSession(threadId);
    onClose();
  }

  return (
    <div
      data-testid="session-popup"
      className="fixed inset-0 z-50 flex items-start justify-center pt-[15vh]"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      {/* Backdrop */}
      <div className="absolute inset-0 bg-black/40 dark:bg-black/60" />

      {/* Popup */}
      <div className="relative w-full max-w-2xl max-h-[60vh] flex flex-col bg-white dark:bg-stone-900 rounded-xl shadow-2xl border border-stone-200 dark:border-stone-700">
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 border-b border-stone-200 dark:border-stone-700">
          <h3 className="text-sm font-semibold text-stone-800 dark:text-stone-200">
            All Sessions
          </h3>
          <button
            onClick={onClose}
            className="p-1 rounded hover:bg-stone-100 dark:hover:bg-stone-800 transition-colors"
          >
            <X className="w-4 h-4 text-stone-500" />
          </button>
        </div>

        {/* Search */}
        <div className="px-4 py-3 border-b border-stone-200 dark:border-stone-700">
          <div className="flex items-center gap-2 px-3 py-1.5 rounded-md bg-stone-100 dark:bg-stone-800">
            <Search className="w-3.5 h-3.5 text-stone-400" />
            <input
              ref={inputRef}
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search sessions..."
              className="flex-1 bg-transparent text-sm text-stone-700 dark:text-stone-300 placeholder:text-stone-400 focus:outline-none"
            />
            {search && (
              <button onClick={() => setSearch("")}>
                <X className="w-3.5 h-3.5 text-stone-400 hover:text-stone-600" />
              </button>
            )}
          </div>
        </div>

        {/* List */}
        <div className="flex-1 overflow-y-auto px-2 py-2">
          {filtered.length === 0 ? (
            <p className="px-3 py-4 text-sm text-stone-400 dark:text-stone-500 text-center">
              {search ? "No matching sessions" : "No sessions yet"}
            </p>
          ) : (
            filtered.map((session) => (
              <SessionRow
                key={session.thread_id}
                session={session}
                variant="popup"
                isActive={session.thread_id === currentSessionId}
                onSelect={() => handleSelect(session.thread_id)}
                onDelete={() => deleteSession(session.thread_id)}
                onRename={(name) => renameSession(session.thread_id, name)}
                onArchiveToggle={() => archiveSession(session.thread_id)}
              />
            ))
          )}
          {loadingMore && (
            <p className="px-3 py-2 text-xs text-stone-400 dark:text-stone-500 text-center">
              Loading more sessions…
            </p>
          )}
          {unloaded && !loadingMore && (
            <p className="px-3 py-2 text-xs text-stone-400 dark:text-stone-500 text-center">
              More sessions remain unloaded.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

