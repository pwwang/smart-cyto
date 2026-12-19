"use client";

import { useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type ReactElement } from "react";
import { StickyRequests } from "@/components/sticky-requests";
import { ModeSelector } from "@/components/mode-selector";
import { Spinner } from "@/components/ui/spinner";
import type { AgentMode } from "@/lib/agent-mode";

const SCROLL_LOAD_THRESHOLD = 200;
const JUMP_GAP = 8;
const JUMP_MAX_ATTEMPTS = 12;
const SUPPRESS_SCROLL_LOAD_MS = 1200;

interface ChatLayoutProps {
  messageView: ReactElement;
  input: ReactElement;
  suggestionView: ReactElement | null;
  messages?: Array<{ id: string; role: string }>;
  /** Shown centered over the (empty) messages region, never over the input. */
  emptyState?: ReactElement | null;
  /** True when older message pages exist on the server. */
  hasMore?: boolean;
  /** True while an older page is being fetched. */
  loadingEarlier?: boolean;
  /** Fetch and prepend the next older page of messages. */
  onLoadEarlier?: () => void;
  /** Optional one-line muted note shown above the transcript. */
  notice?: string | null;
  /** Session-wide user prompt index passed to StickyRequests. */
  userMessages?: Array<{ id: string; text: string }>;
  /** Gate StickyRequests until the first page of the session has loaded. */
  stickyEnabled?: boolean;
  /** Prompt id whose older page is currently being fetched. */
  loadingTargetId?: string | null;
  /** Called when clicking an unloaded prompt in StickyRequests. */
  onJumpToRequest?: (id: string) => void;
  /** Message id to scroll to once present in the DOM. */
  scrollToId?: string | null;
  /** Called after scrolling to `scrollToId`. */
  onScrollToHandled?: () => void;
  /** True when a run is active but its stream has gone quiet. */
  thinking?: boolean;
  mode: AgentMode;
  onModeChange: (mode: AgentMode) => void;
}

/**
 * Report popup: shows a self-contained HTML report (e.g. the QC report)
 * in a modal iframe. Opened by clicking a `/resource/*.html` link in any
 * assistant message.
 */
function ReportViewer({ url, onClose }: { url: string; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-6"
      onClick={onClose}
    >
      <div
        className="flex h-[85vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-[var(--border)] bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center justify-between border-b border-[var(--border)] px-4 py-2">
          <span className="text-sm font-semibold text-stone-700">Report</span>
          <button
            onClick={onClose}
            className="rounded-md px-2 py-1 text-sm text-stone-500 hover:bg-stone-100"
            aria-label="Close report"
          >
            ✕
          </button>
        </div>
        <iframe src={url} className="h-full w-full flex-1 border-0" />
      </div>
    </div>
  );
}

/**
 * Custom CopilotChat layout that positions suggestion pills just above
 * the chat input box instead of inside the scrollable message area.
 */
export function ChatLayout({
  messageView,
  input,
  suggestionView,
  emptyState,
  hasMore = false,
  loadingEarlier = false,
  onLoadEarlier,
  notice,
  userMessages,
  stickyEnabled,
  loadingTargetId,
  onJumpToRequest,
  scrollToId,
  onScrollToHandled,
  thinking = false,
  mode,
  onModeChange,
}: ChatLayoutProps) {
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const pendingPrependRef = useRef<{ scrollHeight: number; scrollTop: number } | null>(null);
  const skipNextAutoScrollRef = useRef(false);
  const suppressScrollLoadUntilRef = useRef(0);
  const jumpAttemptsRef = useRef(0);
  const [reportUrl, setReportUrl] = useState<string | null>(null);

  const onLoadEarlierRef = useRef(onLoadEarlier);
  onLoadEarlierRef.current = onLoadEarlier;
  const hasMoreRef = useRef(hasMore);
  hasMoreRef.current = hasMore;
  const loadingEarlierRef = useRef(loadingEarlier);
  loadingEarlierRef.current = loadingEarlier;

  // Restore scroll position after prepending an older page so the viewport stays anchored.
  useLayoutEffect(() => {
    const pending = pendingPrependRef.current;
    const container = scrollContainerRef.current;
    if (!pending || !container) return;
    const delta = container.scrollHeight - pending.scrollHeight;
    if (delta > 0) {
      container.scrollTop = pending.scrollTop + delta;
      pendingPrependRef.current = null;
      skipNextAutoScrollRef.current = true;
    } else if (!loadingEarlier) {
      pendingPrependRef.current = null;
    }
  });

  // Scroll a jump target into view once its page has rendered. Declared after
  // the anchor-restore effect above so an in-flight prepend cannot overwrite it.
  // A late-prepended page can shift the target after the first scroll with no
  // further React commit, so the correction loop runs on animation frames
  // instead of re-checking on each commit.
  const scrollToIdRef = useRef(scrollToId);
  scrollToIdRef.current = scrollToId;
  const onScrollToHandledRef = useRef(onScrollToHandled);
  onScrollToHandledRef.current = onScrollToHandled;
  const jumpFrameRef = useRef<number | null>(null);

  // A jump's programmatic scroll can cross the top-of-scroll threshold; keep
  // the load handler quiet for the duration of the jump.
  const armScrollLoadGuard = () => {
    suppressScrollLoadUntilRef.current = Date.now() + SUPPRESS_SCROLL_LOAD_MS;
  };

  // One measure-and-correct step: re-measure, scroll the remaining delta, and
  // schedule the next frame. Finish once the target sits at its place, the
  // browser clamps scrollTop (unreachable), or the attempt budget runs out.
  const settleJump = () => {
    jumpFrameRef.current = null;
    const id = scrollToIdRef.current;
    const container = scrollContainerRef.current;
    if (!id || !container) return;
    const nodes = container.querySelectorAll<HTMLElement>("[data-request-id]");
    let target: HTMLElement | null = null;
    for (const node of nodes) {
      if (node.dataset.requestId === id) {
        target = node;
        break;
      }
    }
    if (!target) return;
    // How far the target still is from its intended place, JUMP_GAP below the top.
    const delta =
      target.getBoundingClientRect().top -
      container.getBoundingClientRect().top -
      JUMP_GAP;
    if (Math.abs(delta) > 1 && jumpAttemptsRef.current < JUMP_MAX_ATTEMPTS) {
      jumpAttemptsRef.current += 1;
      const before = container.scrollTop;
      container.scrollTop = Math.max(0, before + delta);
      skipNextAutoScrollRef.current = true;
      armScrollLoadGuard();
      // No movement means the browser clamped scrollTop at an end and the
      // target is unreachable — fall through and finish instead of retrying.
      if (container.scrollTop !== before) {
        jumpFrameRef.current = requestAnimationFrame(settleJump);
        return;
      }
    }
    jumpAttemptsRef.current = 0;
    pendingPrependRef.current = null;
    skipNextAutoScrollRef.current = true;
    onScrollToHandledRef.current?.();
    // The jump is over; a genuine top-of-scroll load may resume immediately.
    suppressScrollLoadUntilRef.current = 0;
  };

  // Entry point: start the frame loop once the target is in the DOM (no-op
  // while one is already running). A later commit retries if the page has
  // not rendered yet.
  useLayoutEffect(() => {
    if (!scrollToId) {
      if (jumpFrameRef.current !== null) cancelAnimationFrame(jumpFrameRef.current);
      jumpFrameRef.current = null;
      jumpAttemptsRef.current = 0;
      return;
    }
    // A click arms the guard, but the target may only be paged in later — keep
    // it armed from the moment the jump is requested until it finishes.
    armScrollLoadGuard();
    if (jumpFrameRef.current !== null) return;
    jumpAttemptsRef.current = 0;
    settleJump();
  });

  useEffect(
    () => () => {
      if (jumpFrameRef.current !== null) cancelAnimationFrame(jumpFrameRef.current);
    },
    [],
  );

  // Auto-scroll to bottom when messages change
  useEffect(() => {
    if (pendingPrependRef.current) return;
    if (skipNextAutoScrollRef.current) {
      skipNextAutoScrollRef.current = false;
      return;
    }
    const container = scrollContainerRef.current;
    if (!container) return;
    // Only auto-scroll if user is near the bottom (within 150px)
    const { scrollTop, scrollHeight, clientHeight } = container;
    const isNearBottom = scrollHeight - scrollTop - clientHeight < 150;
    if (isNearBottom) {
      messagesEndRef.current?.scrollIntoView({ behavior: "instant" });
    }
  });

  const beginLoadEarlier = () => {
    if (!hasMoreRef.current || loadingEarlierRef.current || pendingPrependRef.current) {
      return;
    }
    const container = scrollContainerRef.current;
    if (container) {
      pendingPrependRef.current = {
        scrollHeight: container.scrollHeight,
        scrollTop: container.scrollTop,
      };
    }
    onLoadEarlierRef.current?.();
  };

  const handleScroll = () => {
    if (Date.now() < suppressScrollLoadUntilRef.current) return;
    const container = scrollContainerRef.current;
    if (!container) return;
    if (container.scrollTop <= SCROLL_LOAD_THRESHOLD) {
      beginLoadEarlier();
    }
  };

  // Open `/resource/*.html` links (detailed reports) in the popup instead
  // of navigating away from the chat. The agent sometimes writes absolute
  // URLs (e.g. http://localhost:8080/resource/...) — normalize to the
  // frontend origin and open the popup either way, otherwise an absolute
  // URL opens a dead tab instead of the report.
  const handleClick = (e: MouseEvent<HTMLDivElement>) => {
    const anchor = (e.target as HTMLElement).closest("a");
    if (!anchor) return;
    const href = anchor.getAttribute("href") ?? "";
    let pathname = href;
    try {
      pathname = new URL(href, window.location.origin).pathname;
    } catch {
      // Not parseable — treat the raw href as a path
    }
    if (pathname.startsWith("/resource/") && pathname.endsWith(".html")) {
      e.preventDefault();
      setReportUrl(pathname);
    }
  };

  return (
    <div className="copilotKitChat flex flex-col h-full relative" onClick={handleClick}>
      {/* Messages + prompt marker rail — row with the native-scroll transcript
          and the narrow marker rail immediately beside its scrollbar. The
          empty-state overlay is scoped to this box and ignores pointer events,
          so the composer keeps its place and stays usable. */}
      <div className="relative flex flex-1 min-h-0 flex-row">
        <div
          ref={scrollContainerRef}
          onScroll={handleScroll}
          className="h-full min-w-0 flex-1 overflow-y-auto"
        >
          <div className="max-w-3xl mx-auto pb-2">
            {notice && (
              <p
                role="note"
                className="px-4 pt-3 text-center text-xs text-stone-400 dark:text-stone-500"
              >
                {notice}
              </p>
            )}
            {hasMore && (
              <div className="flex justify-center pt-3 pb-1">
                <button
                  type="button"
                  onClick={beginLoadEarlier}
                  disabled={loadingEarlier}
                  className="inline-flex items-center gap-2 rounded-md border border-[var(--border)] px-3 py-1 text-xs text-stone-500 hover:bg-stone-100 disabled:opacity-50 dark:text-stone-400 dark:hover:bg-stone-800"
                >
                  {loadingEarlier ? (
                    <>
                      <Spinner size="sm" />
                      <span>Loading earlier messages…</span>
                    </>
                  ) : (
                    "Load earlier messages"
                  )}
                </button>
              </div>
            )}
            {messageView}
            {thinking && (
              <div
                role="status"
                aria-live="polite"
                data-testid="thinking-indicator"
                className="flex items-center gap-2 px-4 py-2 text-sm text-stone-500 dark:text-stone-400"
              >
                <Spinner size="sm" />
                <span>Thinking…</span>
              </div>
            )}
          </div>
          <div ref={messagesEndRef} />
        </div>
        <StickyRequests
          scrollRef={scrollContainerRef}
          requests={userMessages}
          enabled={stickyEnabled}
          loadingTargetId={loadingTargetId}
          onBeforeScroll={armScrollLoadGuard}
          onJumpToRequest={onJumpToRequest}
        />
        {emptyState && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            {emptyState}
          </div>
        )}
      </div>

      {/* Suggestions — close above the input, always visible */}
      <div className="shrink-0 max-w-3xl mx-auto">{suggestionView}</div>

      {/* Input — pinned to bottom. The mode selector is the marker class's
          absolutely positioned child so it can sit *inside* the composer card
          (CopilotKit's element) — see `.composer-with-mode` in globals.css. */}
      <div className="shrink-0">
        <div className="mx-auto w-full max-w-3xl">
          <div className="composer-with-mode relative">
            {input}
            <ModeSelector mode={mode} onChange={onModeChange} />
          </div>
        </div>
      </div>

      {reportUrl && (
        <ReportViewer url={reportUrl} onClose={() => setReportUrl(null)} />
      )}
    </div>
  );
}
