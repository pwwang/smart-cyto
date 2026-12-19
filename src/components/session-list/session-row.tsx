"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Archive,
  ArchiveRestore,
  Ellipsis,
  MessageSquare,
  Pencil,
  Trash2,
} from "lucide-react";
import type { SessionData } from "@/hooks/use-session-context";

// Geometry of the portalled menu: w-36 (9rem) and its three items plus padding.
const MENU_WIDTH = 144;
const MENU_HEIGHT = 96;
const MENU_GAP = 4;
const VIEWPORT_MARGIN = 8;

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

function run(action: void | Promise<void>) {
  void Promise.resolve(action).catch(() => {});
}

export interface SessionRowProps {
  session: SessionData;
  isActive: boolean;
  /** `sidebar` is the compact row; `popup` shows the creation date. */
  variant?: "sidebar" | "popup";
  onSelect: () => void;
  onDelete: () => void | Promise<void>;
  onRename: (name: string) => void | Promise<void>;
  onArchiveToggle: () => void | Promise<void>;
}

/**
 * One session row with its actions menu (rename / archive / delete). Shared by
 * the sidebar and the "all sessions" popup so both keep the same behaviour:
 * rename in place, and deletion always goes through a confirmation dialog.
 */
export function SessionRow({
  session,
  isActive,
  variant = "sidebar",
  onSelect,
  onDelete,
  onRename,
  onArchiveToggle,
}: SessionRowProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuPosition, setMenuPosition] = useState<{
    top: number;
    left: number;
  } | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState("");
  const [confirming, setConfirming] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const committedRef = useRef(false);
  const cancelledRef = useRef(false);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const actionsRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const selectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const prefetchedRef = useRef(false);

  const title = session.name || "New Session";
  const isPopup = variant === "popup";

  // Warm the state cache on hover so the click's 250 ms double-click delay is
  // spent fetching instead of followed by a fetch.
  function prefetchState(event: React.PointerEvent<HTMLDivElement>) {
    if (prefetchedRef.current || isActive || renaming) return;
    if (event.pointerType === "touch") return;
    prefetchedRef.current = true;
    void fetch(`/api/sessions/${session.thread_id}/state?limit=30`).catch(() => {});
  }

  const clearSelectTimer = useCallback(() => {
    if (selectTimerRef.current !== null) {
      clearTimeout(selectTimerRef.current);
      selectTimerRef.current = null;
    }
  }, []);

  useEffect(() => clearSelectTimer, [clearSelectTimer]);

  useEffect(() => {
    if (renaming) inputRef.current?.select();
  }, [renaming]);

  const placeMenu = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) {
      setMenuOpen(false);
      return;
    }
    const rect = trigger.getBoundingClientRect();
    // The row itself scrolled out of the viewport: nothing left to anchor to.
    if (rect.bottom < 0 || rect.top > window.innerHeight) {
      setMenuOpen(false);
      return;
    }
    // Flip above the trigger when the menu would not fit below it, and keep it
    // inside the viewport horizontally.
    const top =
      window.innerHeight - rect.bottom < MENU_HEIGHT + 8
        ? rect.top - MENU_HEIGHT - MENU_GAP
        : rect.bottom + MENU_GAP;
    const left = Math.max(
      VIEWPORT_MARGIN,
      Math.min(
        rect.right - MENU_WIDTH,
        window.innerWidth - MENU_WIDTH - VIEWPORT_MARGIN
      )
    );
    setMenuPosition({ top: Math.max(VIEWPORT_MARGIN, top), left });
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    function onDown(event: MouseEvent) {
      const target = event.target as Node;
      // The menu is portalled out of the row, so it counts as a second "inside".
      if (actionsRef.current?.contains(target)) return;
      if (menuRef.current?.contains(target)) return;
      setMenuOpen(false);
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setMenuOpen(false);
    }
    function close() {
      setMenuOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    window.addEventListener("resize", close);
    // Follow the row when anything scrolls instead of closing: the transcript
    // auto-scrolls on its own, and a sidebar menu must not vanish because of a
    // scroll elsewhere on the page. placeMenu closes only when the row itself
    // leaves the viewport.
    window.addEventListener("scroll", placeMenu, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", close);
      window.removeEventListener("scroll", placeMenu, true);
    };
  }, [menuOpen, placeMenu]);

  function toggleMenu() {
    if (menuOpen) {
      setMenuOpen(false);
      return;
    }
    placeMenu();
    setMenuOpen(true);
  }

  useEffect(() => {
    if (!confirming) return;
    cancelRef.current?.focus();
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setConfirming(false);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirming]);

  function startRename() {
    clearSelectTimer();
    setMenuOpen(false);
    committedRef.current = false;
    cancelledRef.current = false;
    setDraft(session.name || "");
    setRenaming(true);
  }

  function commitRename() {
    if (committedRef.current || cancelledRef.current) {
      setRenaming(false);
      return;
    }
    committedRef.current = true;
    const name = draft.trim();
    setRenaming(false);
    // Whitespace-only is not a name — the row reverts to its old title.
    if (!name) return;
    run(onRename(name));
  }

  const selectContent = (
    <>
      <MessageSquare
        className={`shrink-0 ${isPopup ? "w-4 h-4" : "w-3.5 h-3.5"} ${
          isActive
            ? "text-stone-600 dark:text-stone-300"
            : "text-stone-400 dark:text-stone-500"
        }`}
      />
      <div className="min-w-0 flex-1">
        <p
          onClick={(event) => {
            // Keyboard activation fires synthetic clicks (detail 0) on the
            // button itself; only pointer clicks on the title are delayed.
            if (event.detail === 0) return;
            event.stopPropagation();
            clearSelectTimer();
            selectTimerRef.current = setTimeout(() => {
              selectTimerRef.current = null;
              onSelect();
            }, 250);
          }}
          onDoubleClick={(event) => {
            event.preventDefault();
            event.stopPropagation();
            clearSelectTimer();
            startRename();
          }}
          className={`select-none ${
            isPopup
              ? "text-sm font-medium text-stone-700 dark:text-stone-300 truncate"
              : `truncate text-left ${
                  isActive
                    ? "text-stone-900 dark:text-stone-100"
                    : "text-stone-600 dark:text-stone-400"
                }`
          }`}
        >
          {title}
        </p>
        {isPopup && (
          <p className="text-[10px] text-stone-400 dark:text-stone-500">
            {new Date(session.created_at).toLocaleDateString()}
          </p>
        )}
      </div>
      {!isPopup && (
        <span className="text-[10px] text-stone-400 dark:text-stone-500 shrink-0 tabular-nums">
          {/* No thread left to load a transcript from — only its artifacts. */}
          {session.thread_exists === false
            ? "artifacts only"
            : relativeTime(session.updated_at)}
        </span>
      )}
    </>
  );

  return (
    <div
      onPointerEnter={prefetchState}
      className={`group flex items-center rounded-md transition-colors ${
        isPopup ? "gap-3 px-3 py-2.5" : "relative gap-2 px-3 py-2 text-sm"
      } ${
        isActive
          ? "bg-stone-200 dark:bg-stone-700"
          : "hover:bg-stone-100 dark:hover:bg-stone-800"
      }`}
    >
      {renaming ? (
        <input
          ref={inputRef}
          data-testid="session-rename-input"
          aria-label="Session name"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={commitRename}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              commitRename();
            } else if (event.key === "Escape") {
              // Keep Escape from also closing the surrounding popup.
              event.stopPropagation();
              cancelledRef.current = true;
              setRenaming(false);
            }
          }}
          className="min-w-0 flex-1 rounded border border-stone-300 bg-white px-1 py-0.5 text-sm text-stone-800 outline-none focus:border-stone-500 dark:border-stone-600 dark:bg-stone-800 dark:text-stone-100"
        />
      ) : (
        <button
          type="button"
          onClick={onSelect}
          aria-current={isActive ? "true" : undefined}
          className={`flex min-w-0 flex-1 items-center text-left ${
            isPopup ? "gap-3" : "gap-2"
          }`}
        >
          {selectContent}
        </button>
      )}

      <div
        ref={actionsRef}
        className={
          isPopup
            ? "relative flex shrink-0 items-center gap-0.5"
            : "absolute right-1 top-1/2 flex -translate-y-1/2 items-center gap-0.5"
        }
        onKeyDown={(event) => {
          if (event.key === "Escape" && menuOpen) {
            event.stopPropagation();
            setMenuOpen(false);
          }
        }}
      >
        <button
          ref={triggerRef}
          type="button"
          data-testid="session-menu"
          aria-label="Session actions"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          onClick={toggleMenu}
          className={`rounded p-1 opacity-0 transition-all hover:bg-stone-300 focus-visible:opacity-100 group-hover:opacity-100 dark:hover:bg-stone-600 ${
            isPopup
              ? ""
              : isActive
                ? "bg-stone-200 dark:bg-stone-700"
                : "bg-stone-100 dark:bg-stone-800"
          }`}
        >
          <Ellipsis className="w-3.5 h-3.5 text-stone-500 dark:text-stone-400" />
        </button>

        {menuOpen &&
          createPortal(
            <div
              ref={menuRef}
              role="menu"
              style={{
                position: "fixed",
                top: menuPosition?.top ?? 0,
                left: menuPosition?.left ?? 0,
              }}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  event.stopPropagation();
                  setMenuOpen(false);
                }
              }}
              className="z-[60] w-36 rounded-md border border-stone-200 bg-white py-1 shadow-lg dark:border-stone-700 dark:bg-stone-900"
            >
              <button
                type="button"
                role="menuitem"
                onClick={startRename}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-stone-600 hover:bg-stone-100 dark:text-stone-300 dark:hover:bg-stone-800"
              >
                <Pencil className="w-3 h-3" />
                Rename
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setMenuOpen(false);
                  run(onArchiveToggle());
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-stone-600 hover:bg-stone-100 dark:text-stone-300 dark:hover:bg-stone-800"
              >
                {session.archived ? (
                  <ArchiveRestore className="w-3 h-3" />
                ) : (
                  <Archive className="w-3 h-3" />
                )}
                {session.archived ? "Unarchive" : "Archive"}
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setMenuOpen(false);
                  setConfirming(true);
                }}
                className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950"
              >
                <Trash2 className="w-3 h-3" />
                Delete
              </button>
            </div>,
            document.body
          )}
      </div>

      {confirming && (
        <div
          className="fixed inset-0 z-[70] flex items-center justify-center bg-black/40 dark:bg-black/60"
          onClick={(event) => {
            if (event.target === event.currentTarget) setConfirming(false);
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.stopPropagation();
              setConfirming(false);
            }
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            data-testid="session-delete-confirm"
            className="w-full max-w-sm rounded-xl border border-stone-200 bg-white p-4 shadow-2xl dark:border-stone-700 dark:bg-stone-900"
          >
            <h3 className="text-sm font-semibold text-stone-800 dark:text-stone-100">
              Delete session?
            </h3>
            <p className="mt-2 text-xs text-stone-500 dark:text-stone-400">
              “{title}” and its files and transcript will be removed. This
              cannot be undone.
            </p>
            <div className="mt-4 flex justify-end gap-2">
              <button
                ref={cancelRef}
                type="button"
                onClick={() => setConfirming(false)}
                className="rounded-md px-3 py-1.5 text-xs text-stone-600 hover:bg-stone-100 dark:text-stone-300 dark:hover:bg-stone-800"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  setConfirming(false);
                  run(onDelete());
                }}
                className="rounded-md bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-700"
              >
                Delete
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
