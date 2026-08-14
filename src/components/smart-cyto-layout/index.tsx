"use client";

import type { ReactNode } from "react";

interface SmartCytoLayoutProps {
  chatContent: ReactNode;
  sidebarContent?: ReactNode;
}

export function SmartCytoLayout({ chatContent, sidebarContent }: SmartCytoLayoutProps) {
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
      </aside>

      {/* Chat Content */}
      <div className="max-h-full flex flex-col flex-1 min-w-0 dark:bg-stone-950 max-lg:px-4">
        <div className="flex-1 min-h-0 overflow-y-auto pt-6 pb-6">{chatContent}</div>
      </div>
    </div>
  );
}
