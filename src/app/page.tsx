"use client";

import { useEffect, useRef } from "react";
import { SmartCytoLayout } from "@/components/smart-cyto-layout";
import { SubAgentMonitor } from "@/components/subagent-monitor";
import { SessionList } from "@/components/session-list";
import { useSessionContext } from "@/hooks/use-session-context";
import { useGenerativeUIExamples, useExampleSuggestions } from "@/hooks";
import { useFrontendTool, useAgent } from "@copilotkit/react-core/v2";
import { CopilotChat } from "@copilotkit/react-core/v2";
import { z } from "zod";

export default function HomePage() {
  useGenerativeUIExamples();
  useExampleSuggestions();

  const {
    currentSessionId,
    isLoading,
    refreshSessions,
  } = useSessionContext();

  // Get the agent for the current thread so we can restore message history
  // from the LangGraph checkpointer when switching sessions.
  // useAgent shares clones via a global cache, so this is the same agent
  // instance that CopilotChat uses internally.
  const { agent } = useAgent({ threadId: currentSessionId ?? undefined });

  // Track which thread we last loaded so we only fetch on actual changes
  const lastLoadedRef = useRef<string | null>(null);

  useEffect(() => {
    if (!currentSessionId || !agent) return;
    if (lastLoadedRef.current === currentSessionId) return;
    lastLoadedRef.current = currentSessionId;

    let cancelled = false;
    async function loadHistory() {
      try {
        const res = await fetch(
          `/api/sessions/${currentSessionId}/state`
        );
        if (!res.ok || cancelled) return;
        const { messages, async_tasks } = await res.json();
        if (!cancelled && messages.length > 0) {
          agent.setMessages(messages);
        }
        if (!cancelled && async_tasks && Object.keys(async_tasks).length > 0) {
          agent.setState({ ...agent.state, async_tasks });
        }
      } catch (err) {
        console.warn("Failed to load thread history:", err);
      }
    }
    loadHistory();

    return () => {
      cancelled = true;
    };
  }, [currentSessionId, agent]);

  // Frontend tool: agent can set the thread title
  useFrontendTool({
    name: "set_thread_title",
    description:
      "Set a short 2-5 word title for the current conversation thread. " +
      "Call this after your first substantive response in a new conversation.",
    parameters: z.object({
      title: z
        .string()
        .describe("2-5 word title summarizing the conversation"),
    }),
    handler: async ({ title }, { agent }) => {
      // Use agent.threadId (the thread this agent run is on) rather than
      // the React state currentSessionId, in case the user switched sessions
      // between when the run started and when the tool is called.
      const threadId = agent.threadId;
      if (!threadId) {
        console.warn("set_thread_title: agent.threadId is undefined");
        return;
      }
      try {
        const res = await fetch(`/api/sessions/${threadId}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: title }),
        });
        if (!res.ok) {
          console.warn(
            `set_thread_title: PATCH failed with ${res.status}`
          );
          return;
        }
        refreshSessions();
      } catch (err) {
        console.warn("set_thread_title: network error", err);
      }
    },
  });

  return (
    <SmartCytoLayout
      chatContent={
        // Don't render CopilotChat until the session is loaded. Rendering
        // with threadId=undefined triggers the AG-UI agent to create a
        // phantom thread, which causes a message-count mismatch and
        // "Message not found" errors when the real session loads.
        !isLoading && currentSessionId ? (
          <CopilotChat
            key={currentSessionId}
            threadId={currentSessionId}
            attachments={{ enabled: true }}
            input={{ disclaimer: () => null, className: "pb-6" }}
          />
        ) : !isLoading && !currentSessionId ? (
          <div className="flex items-center justify-center h-full text-stone-400 text-sm">
            Click + in the Sessions sidebar to start a new conversation
          </div>
        ) : (
          <div className="flex items-center justify-center h-full text-stone-400">
            Loading session…
          </div>
        )
      }
      sidebarContent={
        <>
          <SessionList />
          <SubAgentMonitor threadId={currentSessionId} />
        </>
      }
    />
  );
}
