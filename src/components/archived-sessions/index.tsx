"use client";

import { useState } from "react";
import { useSessionContext } from "@/hooks/use-session-context";
import { SessionRow } from "@/components/session-list/session-row";

/**
 * The archived half of the session sidebar. Sits pinned above the async
 * subagent monitor, level with it, so archived sessions are reachable without
 * scrolling the active list. Hidden entirely when nothing is archived.
 */
export function ArchivedSessions() {
  const {
    archivedSessions,
    currentSessionId,
    switchSession,
    deleteSession,
    renameSession,
    unarchiveSession,
    loadArchivedSessions,
  } = useSessionContext();
  const [open, setOpen] = useState(false);

  function toggle() {
    const next = !open;
    setOpen(next);
    // Fetch the archived rows the first time the section is opened.
    if (next) void Promise.resolve(loadArchivedSessions()).catch(() => {});
  }

  if (archivedSessions.length === 0) return null;

  return (
    <div className="border-t border-[var(--border)]">
      <button
        type="button"
        data-testid="archived-toggle"
        aria-expanded={open}
        onClick={toggle}
        className="w-full flex items-center gap-2 px-4 py-2 text-sm font-medium text-stone-600 dark:text-stone-400 hover:bg-stone-100 dark:hover:bg-stone-800 transition-colors"
      >
        <svg
          className={`w-3 h-3 transition-transform ${open ? "rotate-90" : ""}`}
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M9 5l7 7-7 7"
          />
        </svg>
        Archived
        <span className="ml-auto text-xs text-stone-400">
          {archivedSessions.length} total
        </span>
      </button>

      {open && (
        <div className="max-h-[min(16rem,35vh)] overflow-y-auto [scrollbar-gutter:stable]">
          <div data-testid="archived-rows" className="px-2 space-y-0.5">
            {archivedSessions.map((session) => (
              <SessionRow
                key={session.thread_id}
                session={session}
                variant="sidebar"
                isActive={session.thread_id === currentSessionId}
                onSelect={() => switchSession(session.thread_id)}
                onDelete={() => deleteSession(session.thread_id)}
                onRename={(name) => renameSession(session.thread_id, name)}
                onArchiveToggle={() => unarchiveSession(session.thread_id)}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
