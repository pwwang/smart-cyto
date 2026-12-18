"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Plus, ChevronDown, Settings } from "lucide-react";
import { useSessionContext } from "@/hooks/use-session-context";
import { SettingsDialog } from "@/components/settings";
import { SessionPopup } from "./session-popup";
import { SessionRow } from "./session-row";

function Skeleton() {
  return (
    <div className="space-y-1 px-2">
      {Array.from({ length: 3 }).map((_, i) => (
        <div key={i} className="flex items-center gap-2 px-3 py-2">
          <div className="w-3.5 h-3.5 rounded bg-stone-200 dark:bg-stone-700 animate-pulse" />
          <div className="flex-1 h-3 rounded bg-stone-200 dark:bg-stone-700 animate-pulse" />
        </div>
      ))}
    </div>
  );
}

export function SessionList() {
  const {
    sessions,
    currentSessionId,
    isLoading,
    createSession,
    switchSession,
    deleteSession,
    renameSession,
    archiveSession,
  } = useSessionContext();
  const [showPopup, setShowPopup] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const [clipped, setClipped] = useState(false);

  const measure = useCallback(() => {
    const el = listRef.current;
    if (!el) return;
    // Sub-pixel layout maths makes exact equality unreliable.
    setClipped(el.scrollHeight - el.clientHeight > 1);
  }, []);

  useEffect(() => {
    measure();
  }, [measure, sessions]);

  useEffect(() => {
    if (typeof ResizeObserver === "undefined") return;
    const el = listRef.current;
    if (!el) return;
    // The sidebar is resizable and rows change height; re-measure both the
    // list's box and its content.
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    if (el.firstElementChild) observer.observe(el.firstElementChild);
    return () => observer.disconnect();
  }, [measure, sessions]);

  // No pill while loading, and an empty list has nothing below the fold.
  const showButton = !isLoading && sessions.length > 0 && clipped;

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* Header */}
      <div className="flex shrink-0 items-center justify-between px-4 py-3">
        <span className="text-xs font-semibold text-stone-500 dark:text-stone-400 uppercase tracking-wider">
          Sessions
        </span>
        <div className="flex items-center gap-0.5">
          <button
            type="button"
            onClick={() => setShowSettings(true)}
            className="p-1 rounded hover:bg-stone-200 dark:hover:bg-stone-700 transition-colors"
            title="Settings"
            aria-label="Settings"
            data-testid="settings-button"
          >
            <Settings className="w-4 h-4 text-stone-500 dark:text-stone-400" />
          </button>
          <button
            onClick={createSession}
            className="p-1 rounded hover:bg-stone-200 dark:hover:bg-stone-700 transition-colors"
            title="New session"
          >
            <Plus className="w-4 h-4 text-stone-500 dark:text-stone-400" />
          </button>
        </div>
      </div>

      {/* Session list — clipped, never scrolled. The More pill below is the
          only way past the fold. */}
      {isLoading ? (
        <Skeleton />
      ) : sessions.length === 0 ? (
        <p className="px-4 py-3 text-xs text-stone-400 dark:text-stone-500">
          No sessions yet. Start a new chat.
        </p>
      ) : (
        <div
          ref={listRef}
          className="flex-1 min-h-0 overflow-hidden px-2 space-y-0.5"
        >
          {sessions.map((session) => (
            <SessionRow
              key={session.thread_id}
              session={session}
              isActive={session.thread_id === currentSessionId}
              onSelect={() => switchSession(session.thread_id)}
              onDelete={() => deleteSession(session.thread_id)}
              onRename={(name) => renameSession(session.thread_id, name)}
              onArchiveToggle={() => archiveSession(session.thread_id)}
            />
          ))}
        </div>
      )}

      {showButton && (
        <div
          data-testid="more-sticky"
          className="shrink-0 bg-[var(--secondary)] pt-1 border-t border-[var(--border)]"
        >
          <button
            onClick={() => setShowPopup(true)}
            className="mx-auto my-1 flex w-auto cursor-pointer items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--background)] px-3 py-1 text-xs font-medium text-stone-500 shadow-sm transition-colors hover:bg-stone-100 hover:text-stone-700 dark:text-stone-400 dark:hover:bg-stone-800"
          >
            <ChevronDown className="w-3 h-3" />
            More
          </button>
        </div>
      )}

      {/* Session popup */}
      {showPopup && (
        <SessionPopup onClose={() => setShowPopup(false)} />
      )}

      {/* Settings */}
      {showSettings && (
        <SettingsDialog onClose={() => setShowSettings(false)} />
      )}
    </div>
  );
}
