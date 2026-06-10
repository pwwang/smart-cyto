"use client";

import { useEffect, useRef } from "react";
import { SmartCytoLayout } from "@/components/smart-cyto-layout";
import { SubAgentMonitor } from "@/components/subagent-monitor";
import { SessionList } from "@/components/session-list";
import { useSessionContext } from "@/hooks/use-session-context";
import { useGenerativeUIExamples, useExampleSuggestions } from "@/hooks";
import { useAgent, UseAgentUpdate } from "@copilotkit/react-core/v2";
import { CopilotChat } from "@copilotkit/react-core/v2";
import { ChatLayout } from "@/components/chat-layout";

export default function HomePage() {
  useGenerativeUIExamples();
  useExampleSuggestions();

  const {
    currentSessionId,
    isLoading,
    sessions,
    refreshSessions,
  } = useSessionContext();

  // Get the agent for the current thread so we can restore message history
  // from the LangGraph checkpointer when switching sessions.
  // useAgent shares clones via a global cache, so this is the same agent
  // instance that CopilotChat uses internally.
  // OnStateChanged subscription ensures agent.state triggers re-renders
  // so we can detect the first exchange for sidebar title refresh.
  const { agent } = useAgent({
    threadId: currentSessionId ?? undefined,
    updates: [UseAgentUpdate.OnStateChanged],
  });

  // Track which thread we last loaded so we only fetch on actual changes
  const lastLoadedRef = useRef<string | null>(null);
  // Timers for delayed sidebar refresh after first exchange
  const titleTimersRef = useRef<ReturnType<typeof setTimeout>[]>([]);

  // Clear any pending title-refresh timers when switching sessions
  useEffect(() => {
    for (const t of titleTimersRef.current) clearTimeout(t);
    titleTimersRef.current = [];
  }, [currentSessionId]);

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

  // After the first exchange completes, refresh the session list so the
  // auto-generated title appears in the sidebar. The title middleware runs
  // asynchronously (LLM call + thread update), so we schedule a delayed
  // refresh to give it time to finish.
  useEffect(() => {
    if (!currentSessionId || !agent) return;
    const messages = agent.state?.messages;
    if (!messages || messages.length < 2) return;
    // Skip if this session already has a title or pending timers
    if (titleTimersRef.current.length > 0) return;
    const current = sessions.find((s) => s.thread_id === currentSessionId);
    if (current?.name) return;

    // First refresh at 3s (typical LLM latency), retry at 6s
    titleTimersRef.current = [
      setTimeout(() => {
        refreshSessions();
        titleTimersRef.current = [];
      }, 3000),
      setTimeout(() => {
        refreshSessions();
        titleTimersRef.current = [];
      }, 6000),
    ];
  }, [currentSessionId, agent, agent?.state, sessions, refreshSessions]);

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
          >
            {(props) => <ChatLayout {...props} />}
          </CopilotChat>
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
