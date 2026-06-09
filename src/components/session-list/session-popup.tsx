"use client";

import { useState, useEffect, useRef } from "react";
import { X, Search, MessageSquare } from "lucide-react";
import { useSessionContext, type SessionData } from "@/hooks/use-session-context";

interface SessionPopupProps {
  onClose: () => void;
}

export function SessionPopup({ onClose }: SessionPopupProps) {
  const {
    sessions,
    currentSessionId,
    switchSession,
    deleteSession,
  } = useSessionContext();
  const [search, setSearch] = useState("");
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

  const filtered = search
    ? sessions.filter((s) =>
        (s.name || "").toLowerCase().includes(search.toLowerCase())
      )
    : sessions;

  function handleSelect(threadId: string) {
    switchSession(threadId);
    onClose();
  }

  return (
    <div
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
              <SessionPopupItem
                key={session.thread_id}
                session={session}
                isActive={session.thread_id === currentSessionId}
                onSelect={() => handleSelect(session.thread_id)}
                onDelete={() => deleteSession(session.thread_id)}
              />
            ))
          )}
        </div>
      </div>
    </div>
  );
}

function SessionPopupItem({
  session,
  isActive,
  onSelect,
  onDelete,
}: {
  session: SessionData;
  isActive: boolean;
  onSelect: () => void;
  onDelete: () => void;
}) {
  return (
    <div
      onClick={onSelect}
      className={`flex items-center gap-3 px-3 py-2.5 rounded-md cursor-pointer transition-colors group ${
        isActive
          ? "bg-stone-200 dark:bg-stone-700"
          : "hover:bg-stone-100 dark:hover:bg-stone-800"
      }`}
    >
      <MessageSquare
        className={`w-4 h-4 shrink-0 ${
          isActive
            ? "text-stone-600 dark:text-stone-300"
            : "text-stone-400 dark:text-stone-500"
        }`}
      />
      <div className="flex-1 min-w-0">
        <p className="text-sm font-medium text-stone-700 dark:text-stone-300 truncate">
          {session.name || "New Session"}
        </p>
        <p className="text-[10px] text-stone-400 dark:text-stone-500">
          {new Date(session.created_at).toLocaleDateString()}
        </p>
      </div>
      <button
        onClick={(e) => {
          e.stopPropagation();
          onDelete();
        }}
        className="shrink-0 p-1 rounded opacity-0 group-hover:opacity-100 hover:bg-stone-300 dark:hover:bg-stone-600 transition-all"
        title="Delete session"
      >
        <X className="w-3.5 h-3.5 text-stone-500 dark:text-stone-400" />
      </button>
    </div>
  );
}
