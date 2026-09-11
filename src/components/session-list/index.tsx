"use client";

import { useState } from "react";
import { Plus, X, MessageSquare, Ellipsis } from "lucide-react";
import { useSessionContext, type SessionData } from "@/hooks/use-session-context";
import { SessionPopup } from "./session-popup";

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

function SessionItem({
  session,
  isActive,
  onClick,
  onDelete,
}: {
  session: SessionData;
  isActive: boolean;
  onClick: () => void;
  onDelete: () => void;
}) {
  const [hovered, setHovered] = useState(false);

  return (
    <button
      onClick={onClick}
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      className={`w-full flex items-center gap-2 px-3 py-2 text-left text-sm rounded-md transition-colors group ${
        isActive
          ? "bg-stone-200 dark:bg-stone-700 text-stone-900 dark:text-stone-100"
          : "text-stone-600 dark:text-stone-400 hover:bg-stone-100 dark:hover:bg-stone-800"
      }`}
    >
      <MessageSquare
        className={`w-3.5 h-3.5 shrink-0 ${
          isActive
            ? "text-stone-700 dark:text-stone-300"
            : "text-stone-400 dark:text-stone-500"
        }`}
      />
      <span className="truncate flex-1 text-left">
        {session.name || "New Session"}
      </span>
      <span className="text-[10px] text-stone-400 dark:text-stone-500 shrink-0 tabular-nums">
        {/* No thread left to load a transcript from — only its artifacts. */}
        {session.thread_exists === false
          ? "artifacts only"
          : relativeTime(session.updated_at)}
      </span>
      {hovered && (
        <span
          onClick={(e) => {
            e.stopPropagation();
            onDelete();
          }}
          className="shrink-0 p-0.5 rounded hover:bg-stone-300 dark:hover:bg-stone-600 transition-colors"
          title="Delete session"
        >
          <X className="w-3 h-3" />
        </span>
      )}
    </button>
  );
}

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
  } = useSessionContext();
  const [showPopup, setShowPopup] = useState(false);

  const recentSessions = sessions.slice(0, 10);
  const hasMore = sessions.length > 10;

  return (
    <div className="flex flex-col shrink-0">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3">
        <span className="text-xs font-semibold text-stone-500 dark:text-stone-400 uppercase tracking-wider">
          Sessions
        </span>
        <button
          onClick={createSession}
          className="p-1 rounded hover:bg-stone-200 dark:hover:bg-stone-700 transition-colors"
          title="New session"
        >
          <Plus className="w-4 h-4 text-stone-500 dark:text-stone-400" />
        </button>
      </div>

      {/* Session list */}
      {isLoading ? (
        <Skeleton />
      ) : recentSessions.length === 0 ? (
        <p className="px-4 py-3 text-xs text-stone-400 dark:text-stone-500">
          No sessions yet. Start a new chat.
        </p>
      ) : (
        <div className="px-2 space-y-0.5">
          {recentSessions.map((session) => (
            <SessionItem
              key={session.thread_id}
              session={session}
              isActive={session.thread_id === currentSessionId}
              onClick={() => switchSession(session.thread_id)}
              onDelete={() => deleteSession(session.thread_id)}
            />
          ))}
        </div>
      )}

      {/* More... button */}
      {hasMore && (
        <button
          onClick={() => setShowPopup(true)}
          className="w-full cursor-pointer flex items-center gap-2 px-5 py-2 mb-1 text-xs text-stone-500 hover:text-stone-700 dark:hover:text-stone-300 text-left hover:bg-stone-100 dark:hover:bg-stone-800 transition-colors rounded-md"
        >
          <Ellipsis className="w-3.5 h-3.5 shrink-0 text-stone-400 dark:text-stone-500" />
          <span className="italic">More...</span>
        </button>
      )}

      {/* Session popup */}
      {showPopup && (
        <SessionPopup onClose={() => setShowPopup(false)} />
      )}
    </div>
  );
}
