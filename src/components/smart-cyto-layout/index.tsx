"use client";

import { useEffect, useState, type ReactNode } from "react";
import { PanelRightClose, PanelRightOpen } from "lucide-react";

interface SmartCytoLayoutProps {
  chatContent: ReactNode;
  sidebarContent?: ReactNode;
  /** Rendered at the foot of the left sidebar (the sign-out control). */
  sidebarFooter?: ReactNode;
  artifactContent?: ReactNode;
}

// Persisted so the panel stays where the user left it across reloads.
const COLLAPSED_KEY = "smart-cyto:artifact-panel-collapsed";

export function SmartCytoLayout({
  chatContent,
  sidebarContent,
  sidebarFooter,
  artifactContent,
}: SmartCytoLayoutProps) {
  const [collapsed, setCollapsed] = useState(false);

  // Read after mount, not in the initializer: localStorage is absent during
  // SSR, and a differing initial value would be a hydration mismatch.
  useEffect(() => {
    try {
      if (localStorage.getItem(COLLAPSED_KEY) === "1") setCollapsed(true);
    } catch {
      // localStorage unavailable — start expanded
    }
  }, []);

  function toggleCollapsed() {
    const next = !collapsed;
    setCollapsed(next);
    try {
      localStorage.setItem(COLLAPSED_KEY, next ? "1" : "0");
    } catch {
      // localStorage unavailable — the choice just won't survive reloads
    }
  }

  return (
    <div className="h-full flex flex-row">
      {/* Left Sidebar — hidden on small screens (w-96 exceeds the viewport
          below ~800px and squeezes the chat to zero width; a proper mobile
          drawer layout is deferred) */}
      <aside className="w-96 h-full flex-col shrink-0 border-r border-[var(--border)] bg-[var(--secondary)] hidden lg:flex">
        {/* Logo */}
        <div className="shrink-0 pt-6 px-4 pb-4">
          <div className="flex items-center gap-2">
            <img
              src="/smart-cyto.png"
              alt="Smart-Cyto"
              className="h-14"
            />
            <span className="font-extrabold text-xl">Smart-Cyto</span>
          </div>
        </div>

        {/* Sidebar content area — scrollable, fills remaining space */}
        <div className="flex-1 min-h-0 overflow-y-auto flex flex-col">
          {sidebarContent}
        </div>

        {/* Pinned footer: the signed-in account and its sign-out control */}
        {sidebarFooter}
      </aside>

      {/* Chat Content */}
      <div className="max-h-full flex flex-col flex-1 min-w-0 dark:bg-stone-950 max-lg:px-4">
        <div className="flex-1 min-h-0 overflow-y-auto pt-6 pb-6">{chatContent}</div>
      </div>

      {/* Right Sidebar — artifacts for the current session. Collapsed it keeps
          a rail, so the toggle stays reachable. Hidden below lg like the left
          one rather than squeezing the chat. */}
      {artifactContent &&
        (collapsed ? (
          <aside className="w-9 h-full shrink-0 border-l border-[var(--border)] bg-[var(--secondary)] hidden lg:flex flex-col items-center py-4">
            <button
              onClick={toggleCollapsed}
              title="Show artifacts"
              aria-label="Show artifacts"
              className="rounded p-1 text-stone-500 hover:bg-stone-200 dark:text-stone-400 dark:hover:bg-stone-700"
            >
              <PanelRightOpen className="w-4 h-4" />
            </button>
          </aside>
        ) : (
          <aside className="w-80 h-full shrink-0 border-l border-[var(--border)] bg-[var(--secondary)] hidden lg:flex flex-col">
            <div className="flex shrink-0 items-center justify-between px-4 py-3">
              <span className="text-xs font-semibold uppercase tracking-wider text-stone-500 dark:text-stone-400">
                Artifacts
              </span>
              <button
                onClick={toggleCollapsed}
                title="Hide artifacts"
                aria-label="Hide artifacts"
                className="rounded p-1 text-stone-500 hover:bg-stone-200 dark:text-stone-400 dark:hover:bg-stone-700"
              >
                <PanelRightClose className="w-4 h-4" />
              </button>
            </div>
            <div className="flex-1 min-h-0 overflow-hidden">{artifactContent}</div>
          </aside>
        ))}
    </div>
  );
}
