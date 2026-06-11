"use client";

import { useEffect, useRef, type ReactElement } from "react";

interface ChatLayoutProps {
  messageView: ReactElement;
  input: ReactElement;
  suggestionView: ReactElement | null;
  messages?: Array<{ id: string; role: string }>;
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

  return (
    <div className="copilotKitChat flex flex-col h-full relative">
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
    </div>
  );
}
