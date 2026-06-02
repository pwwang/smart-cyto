"use client";

import type { ReactNode } from "react";
import { useState } from "react";
// import { ModeToggle } from "./mode-toggle";
import { useFrontendTool } from "@copilotkit/react-core/v2";

interface SmartCytoLayoutProps {
  chatContent: ReactNode;
  appContent?: ReactNode;
  sidebarContent?: ReactNode;
}

export function SmartCytoLayout({ chatContent, appContent, sidebarContent }: SmartCytoLayoutProps) {
  const [mode, setMode] = useState<"chat" | "app">("chat");

  // useFrontendTool({
  //   name: "enableAppMode",
  //   description:
  //     "Enable app mode, make sure its open when interacting with todos.",
  //   handler: async () => {
  //     setMode("app");
  //   },
  // });

  useFrontendTool({
    name: "enableChatMode",
    description: "Enable chat mode",
    handler: async () => {
      setMode("chat");
    },
  });

  return (
    <div className="h-full flex flex-row">
      {/* <ModeToggle mode={mode} onModeChange={setMode} /> */}

      {/* Left Sidebar */}
      <aside className="w-96 h-full flex flex-col shrink-0 border-r border-[var(--border)] bg-[var(--secondary)]">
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
      <div
        className={`max-h-full flex flex-col dark:bg-stone-950 ${
          mode === "app"
            ? "w-1/3 px-6 max-lg:hidden"
            : "flex-1 min-w-0 max-lg:px-4"
        }`}
      >
        <div className="flex-1 min-h-0 overflow-y-auto pt-6 pb-6">{chatContent}</div>
      </div>

      {/* State Panel */}
      {/* <div
        className={`h-full overflow-hidden ${
          mode === "app"
            ? "w-2/3 max-lg:w-full border-l border-[var(--border)] max-lg:border-l-0"
            : "w-0 border-l-0"
        }`}
      >
        <div className="w-full lg:w-[66.666vw] h-full">{appContent}</div>
      </div> */}
    </div>
  );
}
