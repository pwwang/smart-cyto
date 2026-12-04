"use client";

import { useEffect, useRef, useState, type MouseEvent, type ReactElement } from "react";
import { StickyRequests } from "@/components/sticky-requests";
import { ModeSelector } from "@/components/mode-selector";
import type { AgentMode } from "@/lib/agent-mode";

interface ChatLayoutProps {
  messageView: ReactElement;
  input: ReactElement;
  suggestionView: ReactElement | null;
  messages?: Array<{ id: string; role: string }>;
  /** Shown centered over the (empty) messages region, never over the input. */
  emptyState?: ReactElement | null;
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
  mode,
  onModeChange,
}: ChatLayoutProps) {
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const [reportUrl, setReportUrl] = useState<string | null>(null);

  // Auto-scroll to bottom when messages change
  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container) return;
    // Only auto-scroll if user is near the bottom (within 150px)
    const { scrollTop, scrollHeight, clientHeight } = container;
    const isNearBottom = scrollHeight - scrollTop - clientHeight < 150;
    if (isNearBottom) {
      messagesEndRef.current?.scrollIntoView({ behavior: "instant" });
    }
  });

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
      {/* Requests scrolled out of view — a header strip in flow *above* the
          scroller, so the transcript starts below it instead of under it.
          Renders nothing (and reserves no space) while nothing is pinned.
          Its pinning resets with the session because CopilotChat — this whole
          subtree — is keyed on the session id in src/app/page.tsx. */}
      <StickyRequests scrollRef={scrollContainerRef} />

      {/* Messages — scrollable, fills the space the strip above leaves. The
          empty-state overlay is scoped to this box only and ignores pointer
          events, so the composer keeps its place and stays usable. */}
      <div className="relative flex-1 min-h-0">
        <div
          ref={scrollContainerRef}
          className="h-full overflow-y-auto"
        >
          <div className="max-w-3xl mx-auto pb-2">{messageView}</div>
          <div ref={messagesEndRef} />
        </div>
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
