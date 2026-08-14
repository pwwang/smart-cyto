"use client";

import { useEffect, useRef } from "react";
import { SmartCytoLayout } from "@/components/smart-cyto-layout";
import { SubAgentMonitor } from "@/components/subagent-monitor";
import { SessionList } from "@/components/session-list";
import { useSessionContext } from "@/hooks/use-session-context";
import { useGenerativeUIExamples, useSuggestions } from "@/hooks";
import { useAskUserQuestion } from "@/hooks/use-ask-user-question";
import { useAgent, UseAgentUpdate } from "@copilotkit/react-core/v2";
import { CopilotChat } from "@copilotkit/react-core/v2";
import { ChatLayout } from "@/components/chat-layout";

export default function HomePage() {
  useGenerativeUIExamples();
  useSuggestions();
  useAskUserQuestion();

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

  // Keep a stable ref to the agent so effects don't depend on the unstable
  // CopilotKit proxy reference (which changes on every streaming update).
  const agentRef = useRef(agent);
  agentRef.current = agent;

  // Track whether title-refresh timers have been scheduled for this session.
  // Use a string (session ID) rather than a boolean so the flag resets
  // automatically when the session changes.
  const titleTimersScheduledRef = useRef<string | null>(null);
  // Track pending timer IDs so we can clean them up on session switch
  const titleTimerIdsRef = useRef<ReturnType<typeof setTimeout>[]>([]);

  // Clear any pending title-refresh timers when switching sessions
  useEffect(() => {
    for (const t of titleTimerIdsRef.current) clearTimeout(t);
    titleTimerIdsRef.current = [];
    titleTimersScheduledRef.current = null;
  }, [currentSessionId]);

  // Only re-run when the session changes. The agent ref gives us stable
  // access to the latest agent methods without triggering on every render.
  useEffect(() => {
    if (!currentSessionId) return;
    if (lastLoadedRef.current === currentSessionId) return;

    const ag = agentRef.current;
    if (!ag) return;

    let cancelled = false;
    async function loadHistory() {
      try {
        const res = await fetch(
          `/api/sessions/${currentSessionId}/state`
        );
        if (!res.ok || cancelled) return;
        const { messages, async_tasks } = await res.json();
        if (!cancelled && messages.length > 0) {
          ag.setMessages(messages);
        }
        if (!cancelled && async_tasks && Object.keys(async_tasks).length > 0) {
          ag.setState({ ...ag.state, async_tasks });
        }
        // Only mark as loaded after successful fetch — prevents React Strict
        // Mode double-invocation from skipping the real load.
        if (!cancelled) {
          lastLoadedRef.current = currentSessionId;
        }
      } catch (err) {
        console.warn("Failed to load thread history:", err);
      }
    }
    loadHistory();

    return () => {
      cancelled = true;
    };
  }, [currentSessionId]);

  // After the first exchange completes, refresh the session list so the
  // auto-generated title appears in the sidebar. The title middleware runs
  // asynchronously (LLM call + thread update), so we schedule a delayed
  // refresh to give it time to finish.
  //
  // Dependencies: currentSessionId (session switch), sessions (title may
  // appear after refreshSessions), refreshSessions (stable), and
  // agent.state?.messages?.length (a number — only changes when messages
  // are added, NOT on every streaming token, so the effect fires when the
  // first exchange completes without the old re-render storm).
  useEffect(() => {
    if (!currentSessionId) return;
    // Already scheduled title-refresh timers for this session
    if (titleTimersScheduledRef.current === currentSessionId) return;

    const ag = agentRef.current;
    if (!ag) return;
    const messages = ag.state?.messages;
    if (!messages || messages.length < 2) return;

    // If this session already has a title, no need to refresh
    const current = sessions.find((s) => s.thread_id === currentSessionId);
    if (current?.name) {
      // Mark as done so we don't keep checking
      titleTimersScheduledRef.current = currentSessionId;
      return;
    }

    // Schedule delayed refreshes. Store timer IDs for cleanup on session
    // switch (in the effect above). We intentionally do NOT return a
    // cleanup function here — cleanups run when deps change (e.g. sessions
    // updates from the 3s refreshSessions call), which would cancel the
    // 6s retry before it fires. Timer cleanup only happens on session switch.
    titleTimersScheduledRef.current = currentSessionId;

    const t1 = setTimeout(() => {
      refreshSessions();
    }, 3000);
    const t2 = setTimeout(() => {
      refreshSessions();
    }, 6000);

    titleTimerIdsRef.current = [t1, t2];
  }, [currentSessionId, sessions, refreshSessions, agent.state?.messages?.length]);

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
