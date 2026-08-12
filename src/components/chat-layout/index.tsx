"use client";

import { useEffect, useRef, useState, type MouseEvent, type ReactElement } from "react";

interface ChatLayoutProps {
  messageView: ReactElement;
  input: ReactElement;
  suggestionView: ReactElement | null;
  messages?: Array<{ id: string; role: string }>;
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
  // of navigating away from the chat.
  const handleClick = (e: MouseEvent<HTMLDivElement>) => {
    const anchor = (e.target as HTMLElement).closest("a");
    if (!anchor) return;
    const href = anchor.getAttribute("href") ?? "";
    if (href.startsWith("/resource/") && href.endsWith(".html")) {
      e.preventDefault();
      setReportUrl(href);
    }
  };

  return (
    <div className="copilotKitChat flex flex-col h-full relative" onClick={handleClick}>
      {/* Messages — scrollable, fills available space */}
      <div
        ref={scrollContainerRef}
        className="flex-1 min-h-0 overflow-y-auto"
      >
        <div className="max-w-3xl mx-auto pb-2">{messageView}</div>
        <div ref={messagesEndRef} />
      </div>

      {/* Suggestions — close above the input, always visible */}
      <div className="shrink-0 max-w-3xl mx-auto">{suggestionView}</div>

      {/* Input — pinned to bottom */}
      <div className="shrink-0">{input}</div>

      {reportUrl && (
        <ReportViewer url={reportUrl} onClose={() => setReportUrl(null)} />
      )}
    </div>
  );
}
