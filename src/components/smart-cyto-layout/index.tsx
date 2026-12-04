"use client";

import {
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { PanelRightClose, PanelRightOpen } from "lucide-react";
import { clampWidth, shouldShowMore } from "./geometry";

interface SmartCytoLayoutProps {
  chatContent: ReactNode;
  sidebarContent?: ReactNode;
  /**
   * Pinned above the footer, outside the sidebar's scrollable region (the
   * async subagent monitor). Stays visible while the sessions list scrolls.
   */
  sidebarBottom?: ReactNode;
  /** Rendered at the foot of the left sidebar (the sign-out control). */
  sidebarFooter?: ReactNode;
  artifactContent?: ReactNode;
}

// Persisted so the panel stays where the user left it across reloads.
const COLLAPSED_KEY = "smart-cyto:artifact-panel-collapsed";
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
    try {
      if (localStorage.getItem(COLLAPSED_KEY) === "1") setCollapsed(true);
    } catch {
      // localStorage unavailable — start expanded
    }
    setLeftWidth(storedWidth(LEFT_WIDTH_KEY, LEFT_WIDTH));
    setRightWidth(storedWidth(RIGHT_WIDTH_KEY, RIGHT_WIDTH));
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

  // --- "More ..." overflow affordance --------------------------------------

  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const [showMore, setShowMore] = useState(false);

  function measureMore() {
    const el = scrollRef.current;
    if (!el) return;
    setShowMore(shouldShowMore(el.clientHeight, el.scrollHeight, el.scrollTop));
  }

  useEffect(() => {
    measureMore();
    if (typeof ResizeObserver === "undefined") return;
    // The scroller's box changes when the window does; the content's box
    // changes when the sessions list grows. Both can turn overflow on/off.
    const observer = new ResizeObserver(measureMore);
    if (scrollRef.current) observer.observe(scrollRef.current);
    if (contentRef.current) observer.observe(contentRef.current);
    return () => observer.disconnect();
  }, []);

  function scrollToBottom() {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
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

        {/* Sessions area — scrollable, fills the space the pinned bottom slot
            leaves. The "More ..." pill marks content below the fold. */}
        <div className="relative flex-1 min-h-0 flex flex-col">
          <div
            ref={scrollRef}
            onScroll={measureMore}
            className="flex-1 min-h-0 overflow-y-auto"
          >
            <div ref={contentRef} className="flex flex-col pb-16">
              {sidebarContent}
            </div>
          </div>
          {showMore && (
            // A fade under the pill, so the row it sits above reads as
            // continuing past the fold instead of as a row the pill covers.
            // The matching bottom padding on the content keeps the last row
            // reachable when the list is scrolled to the end.
            <div className="pointer-events-none absolute inset-x-0 bottom-0 z-10 flex justify-center bg-gradient-to-t from-[var(--secondary)] via-[var(--secondary)] to-transparent pb-2 pt-6">
              <button
                onClick={scrollToBottom}
                className="pointer-events-auto rounded-full border border-[var(--border)] bg-[var(--secondary)] px-3 py-1 text-xs text-stone-500 shadow-sm hover:bg-stone-100 hover:text-stone-700 dark:text-stone-400 dark:hover:bg-stone-700 dark:hover:text-stone-200"
              >
                More ...
              </button>
            </div>
          )}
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
