"use client";

import {
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { PanelRightClose, PanelRightOpen } from "lucide-react";
import { clampWidth } from "./geometry";
import {
  ARTIFACT_PANEL_COLLAPSED_KEY,
  readPreference,
  subscribePreferenceChange,
  writePreference,
} from "@/lib/preferences";

interface SmartCytoLayoutProps {
  chatContent: ReactNode;
  sidebarContent?: ReactNode;
  /**
   * Pinned above the footer, outside the sidebar's clipping region (the
   * async subagent monitor). Stays visible whatever the sessions list holds.
   */
  sidebarBottom?: ReactNode;
  /** Rendered at the foot of the left sidebar (the sign-out control). */
  sidebarFooter?: ReactNode;
  artifactContent?: ReactNode;
}

// Persisted so the panel stays where the user left it across reloads.
const COLLAPSED_KEY = ARTIFACT_PANEL_COLLAPSED_KEY;
const LEFT_WIDTH_KEY = "smart-cyto:sidebar-width-left";
const RIGHT_WIDTH_KEY = "smart-cyto:sidebar-width-right";

const LEFT_WIDTH = { default: 384, min: 256, max: 560 };
const RIGHT_WIDTH = { default: 320, min: 240, max: 640 };

function storedWidth(
  key: string,
  { default: fallback, min, max }: { default: number; min: number; max: number }
): number {
  try {
    const raw = localStorage.getItem(key);
    const parsed = raw === null ? NaN : Number(raw);
    return Number.isFinite(parsed) ? clampWidth(parsed, min, max) : fallback;
  } catch {
    return fallback;
  }
}

export function SmartCytoLayout({
  chatContent,
  sidebarContent,
  sidebarBottom,
  sidebarFooter,
  artifactContent,
}: SmartCytoLayoutProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [leftWidth, setLeftWidth] = useState(LEFT_WIDTH.default);
  const [rightWidth, setRightWidth] = useState(RIGHT_WIDTH.default);
  const [resizing, setResizing] = useState(false);

  // Read after mount, not in the initializer: localStorage is absent during
  // SSR, and a differing initial value would be a hydration mismatch.
  useEffect(() => {
    if (readPreference(COLLAPSED_KEY) === "1") setCollapsed(true);
    // localStorage unavailable — start expanded
    setLeftWidth(storedWidth(LEFT_WIDTH_KEY, LEFT_WIDTH));
    setRightWidth(storedWidth(RIGHT_WIDTH_KEY, RIGHT_WIDTH));
  }, []);

  // The settings dialog writes the same key; follow it while mounted.
  useEffect(() => {
    return subscribePreferenceChange(COLLAPSED_KEY, () => {
      setCollapsed(readPreference(COLLAPSED_KEY) === "1");
    });
  }, []);

  function toggleCollapsed() {
    const next = !collapsed;
    setCollapsed(next);
    writePreference(COLLAPSED_KEY, next ? "1" : "0");
  }

  // --- Sidebar resizing -----------------------------------------------------

  const dragRef = useRef<{
    side: "left" | "right";
    pointerId: number;
    startX: number;
    startWidth: number;
    width: number;
    moved: boolean;
  } | null>(null);

  function beginResize(side: "left" | "right") {
    return (event: ReactPointerEvent<HTMLDivElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      const width = side === "left" ? leftWidth : rightWidth;
      dragRef.current = {
        side,
        pointerId: event.pointerId,
        startX: event.clientX,
        startWidth: width,
        width,
        moved: false,
      };
      setResizing(true);
    };
  }

  function moveResize(event: ReactPointerEvent<HTMLDivElement>) {
    const drag = dragRef.current;
    if (!drag || event.pointerId !== drag.pointerId) return;
    const bounds = drag.side === "left" ? LEFT_WIDTH : RIGHT_WIDTH;
    const delta =
      drag.side === "left" ? event.clientX - drag.startX : drag.startX - event.clientX;
    // A pointer-down that never moved must not change or persist anything.
    if (!drag.moved && delta === 0) return;
    drag.moved = true;
    const next = clampWidth(drag.startWidth + delta, bounds.min, bounds.max);
    drag.width = next;
    if (drag.side === "left") setLeftWidth(next);
    else setRightWidth(next);
  }

  function endResize(event: ReactPointerEvent<HTMLDivElement>) {
    const drag = dragRef.current;
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    dragRef.current = null;
    setResizing(false);
    if (!drag.moved) return;
    try {
      localStorage.setItem(
        drag.side === "left" ? LEFT_WIDTH_KEY : RIGHT_WIDTH_KEY,
        String(drag.width)
      );
    } catch {
      // localStorage unavailable — the width just won't survive reloads
    }
  }

  return (
    <div className={`h-full flex flex-row ${resizing ? "select-none" : ""}`}>
      {/* Left Sidebar — hidden on small screens (the resizable default exceeds
          the viewport below ~800px and squeezes the chat to zero width; a
          proper mobile drawer layout is deferred) */}
      <aside
        style={{ width: leftWidth }}
        className="relative h-full flex-col shrink-0 border-r border-[var(--border)] bg-[var(--secondary)] hidden lg:flex"
      >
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

        {/* Sessions area — fills the space the pinned bottom slot leaves.
            Content never scrolls: it is clipped to the available height and
            the sidebar content's own "More" pill opens the All-Sessions
            popup. */}
        <div className="relative flex-1 min-h-0 flex flex-col">
          <div className="flex-1 min-h-0 overflow-hidden">
            <div className="flex h-full min-h-0 flex-col">{sidebarContent}</div>
          </div>
        </div>

        {/* Pinned bottom slot: subagent monitor, fixed height, never scrolls */}
        {sidebarBottom}

        {/* Pinned footer: the signed-in account and its sign-out control */}
        {sidebarFooter}

        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize sessions sidebar"
          onPointerDown={beginResize("left")}
          onPointerMove={moveResize}
          onPointerUp={endResize}
          onPointerCancel={endResize}
          className="absolute inset-y-0 right-0 z-10 w-1.5 cursor-col-resize touch-none bg-transparent hover:bg-stone-400/30 dark:hover:bg-stone-500/30"
        />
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
          <aside
            style={{ width: rightWidth }}
            className="relative h-full shrink-0 border-l border-[var(--border)] bg-[var(--secondary)] hidden lg:flex flex-col"
          >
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

            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize artifacts sidebar"
              onPointerDown={beginResize("right")}
              onPointerMove={moveResize}
              onPointerUp={endResize}
              onPointerCancel={endResize}
              className="absolute inset-y-0 left-0 z-10 w-1.5 cursor-col-resize touch-none bg-transparent hover:bg-stone-400/30 dark:hover:bg-stone-500/30"
            />
          </aside>
        ))}
    </div>
  );
}
