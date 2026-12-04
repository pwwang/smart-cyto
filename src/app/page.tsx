"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { SmartCytoLayout } from "@/components/smart-cyto-layout";
import { SubAgentMonitor } from "@/components/subagent-monitor";
import { SessionList } from "@/components/session-list";
import { ArtifactPanel } from "@/components/artifact-panel";
import { LoginGate } from "@/components/auth/login-gate";
import { LogoutButton } from "@/components/auth/logout-button";
import type { AuthUser } from "@/lib/auth";
import { useSessionContext } from "@/hooks/use-session-context";
import { useGenerativeUIExamples, useSuggestions } from "@/hooks";
import { useAskUserQuestion } from "@/hooks/use-ask-user-question";
import { useProposePlan } from "@/hooks/use-propose-plan";
import { useAgentMode } from "@/hooks/use-agent-mode";
import { useAgent, UseAgentUpdate } from "@copilotkit/react-core/v2";
import { CopilotChat } from "@copilotkit/react-core/v2";
import { ChatLayout } from "@/components/chat-layout";
import {
  EmptyChatState,
  shouldShowEmptyState,
} from "@/components/empty-chat-state";
import { isStale, shouldReplace, SYNC_INTERVAL_MS } from "@/lib/session-sync";

/**
 * CopilotKit renders an assistant message's toolbar — the copy button — *after*
 * its tool calls, so in this tool-heavy transcript the icon lands between two
 * rails and reads as a control on the tool block rather than on the prose it
 * actually copies. Re-render the message's own slots with the toolbar above the
 * tool-call view, which puts the copy button back with the text it copies.
 *
 * `children` is the slot's documented override (every slot is
 * `WithSlots<S, Rest>`), so this reorders bound elements rather than hiding
 * anything: prose keeps its copy button, and each tool row carries its own —
 * see src/components/tool-rendering.tsx.
 *
 * A `children` override replaces the message's wrapper as well — CopilotKit
 * renders that branch inside a `display: contents` div — so the wrapper is
 * reproduced here. The message list is a flex column, and without the box the
 * message's own elements become flex items of it, which silently re-spaces the
 * whole transcript.
 *
 * Module-level so the object identity is stable across renders.
 */
const MESSAGE_VIEW = {
  /**
   * Requests carry the hook the sticky stack measures: `data-request-id` is
   * the message id, and the stack reads each request's position from the DOM
   * order of these elements. The slot's render props carry `message` but no
   * index (CopilotChatUserMessageProps), so an index attribute could not be
   * filled in here anyway; the stack derives "3 of 7" from the order instead.
   * See src/components/sticky-requests/index.tsx.
   *
   * The wrapper is reproduced — same classes as CopilotKit's default, since
   * `children` replaces it (as in the assistant branch above). One thing the
   * default does that this cannot: it renders message attachments, which this
   * app disables (see the CopilotChat below).
   */
  userMessage: {
    children: ({ messageRenderer, toolbar, message }: {
      messageRenderer: ReactNode;
      toolbar: ReactNode;
      message: { id: string };
    }) => (
      <div
        className="copilotKitMessage copilotKitUserMessage cpk:flex cpk:flex-col cpk:items-end cpk:group cpk:pt-10"
        data-testid="copilot-user-message"
        data-message-id={message.id}
        data-request-id={message.id}
      >
        {messageRenderer}
        {toolbar}
      </div>
    ),
  },
  assistantMessage: {
    children: ({
      markdownRenderer,
      toolbar,
      toolCallsView,
      toolbarVisible,
      message,
    }: {
      markdownRenderer: ReactNode;
      toolbar: ReactNode;
      toolCallsView: ReactNode;
      /** The slot's own gate: false for a message with no text (or a running one). */
      toolbarVisible?: boolean;
      message: { id: string };
    }) => (
      <div
        className="copilotKitMessage copilotKitAssistantMessage"
        data-testid="copilot-assistant-message"
        data-message-id={message.id}
      >
        {markdownRenderer}
        {toolbarVisible && toolbar}
        {toolCallsView}
      </div>
    ),
  },
};

export default function HomePage() {
  useGenerativeUIExamples();
  useSuggestions();
  useAskUserQuestion();
  useProposePlan();

  const {
    currentSessionId,
    isLoading,
    sessions,
    refreshSessions,
  } = useSessionContext();

  const [authRequired, setAuthRequired] = useState(false);
  // The signed-in account, shown in the sidebar footer. Null in local mode.
  const [user, setUser] = useState<AuthUser | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/auth/me", { credentials: "include" })
      .then((res) => {
        if (!cancelled && res.status === 401) {
          setAuthRequired(true);
          return null;
        }
        return res.ok ? res.json() : null;
      })
      .then((me: AuthUser | null) => {
        // `/auth/me` answers with the anonymous `local` user when auth is off;
        // that is not someone who can sign out, so leave the footer empty.
        if (!cancelled && me && me.id !== "local") setUser(me);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  // Get the agent for the current thread so we can restore message history
  // from the LangGraph checkpointer when switching sessions.
  //
  // CopilotKit 1.71 narrowed useAgent's contract: a bare `threadId` is no
  // longer accepted. Thread-scoping now means `agentId` + `runtimeAgentId` +
  // `threadId`, which registers a PRIVATE agent instance — not the one the
  // chat renders from, so setMessages() below would write somewhere the UI
  // never reads. We therefore bind to the shared registry instance, whose
  // thread comes from CopilotChat's own threadId prop.
  // OnStateChanged subscription ensures agent.state triggers re-renders
  // so we can detect the first exchange for sidebar title refresh.
  const { agent, isReady } = useAgent({
    updates: [UseAgentUpdate.OnStateChanged],
  });

  const { mode, setMode } = useAgentMode(agent);

  // Track which thread we last loaded so we only fetch on actual changes
  const lastLoadedRef = useRef<string | null>(null);

  // Keep a stable ref to the agent so effects don't depend on the unstable
  // CopilotKit proxy reference (which changes on every streaming update).
  const agentRef = useRef(agent);
  agentRef.current = agent;

  // A run can outlive one SSE connection, so "no update for a while" is not
  // proof the run is alive. Track the last update the agent pushed for the
  // stale-stream watchdog below.
  const lastEventAtRef = useRef<number>(Date.now());

  useEffect(() => {
    const ag = agentRef.current;
    if (!ag?.subscribe) return;
    const touch = () => {
      lastEventAtRef.current = Date.now();
    };
    const subscription = ag.subscribe({
      onEvent: touch,
      onMessagesChanged: touch,
      onStateChanged: touch,
      onRunInitialized: touch,
      onRunFinalized: touch,
    });
    return () => subscription.unsubscribe();
  }, [isReady]);

  // Track whether title-refresh timers have been scheduled for this session.
  // Use a string (session ID) rather than a boolean so the flag resets
  // automatically when the session changes.
  const titleTimersScheduledRef = useRef<string | null>(null);
  // Which message batch last triggered an activity refresh, so the bounded
  // poll below runs once per new batch instead of restarting on every
  // sessions update (which would poll forever).
  const activityRefreshedForRef = useRef<string | null>(null);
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

    const ag = agentRef.current;
    if (!ag) return;

    let cancelled = false;
    let syncing = false;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const intervals: ReturnType<typeof setInterval>[] = [];

    // Fetch the checkpointer's state and reconcile the client with it.
    // `force` replaces the client list whatever its length — used for a
    // session switch, and by the watchdog when the stream is presumed dead.
    // Otherwise only a longer server list wins, so a live stream is never
    // fought.
    async function syncFromServer({ force = false }: { force?: boolean } = {}) {
      if (syncing || cancelled) return;
      syncing = true;
      try {
        const res = await fetch(
          `/api/sessions/${currentSessionId}/state`
        );
        if (!res.ok || cancelled) return;
        const { messages, async_tasks } = await res.json();
        if (cancelled) return;
        const clientCount = ag.messages?.length ?? 0;
        if (
          messages.length > 0 &&
          (force || shouldReplace(clientCount, messages.length))
        ) {
          ag.setMessages(messages);
          // The CopilotKit runner replays compacted historic run events on
          // agent connect, which can replace the client message list with a
          // lossy version right after we set the correct one (runs recorded
          // before the corrected final snapshot was added). Re-assert the
          // correct list shortly after if it shrank — a longer list means a
          // new run has legitimately added messages.
          const reassert = setTimeout(() => {
            if (!cancelled && (ag.messages?.length ?? 0) < messages.length) {
              ag.setMessages(messages);
            }
          }, 1500);
          timers.push(reassert);
        }
        if (async_tasks && Object.keys(async_tasks).length > 0) {
          // A redundant setState would fire onStateChanged and make a dead
          // stream look alive to the watchdog — only write a real change.
          if (
            JSON.stringify(async_tasks) !== JSON.stringify(ag.state?.async_tasks)
          ) {
            ag.setState({ ...ag.state, async_tasks });
          }
        }
        // Only mark as loaded after successful fetch — prevents React Strict
        // Mode double-invocation from skipping the real load.
        if (!cancelled) {
          lastLoadedRef.current = currentSessionId;
        }
      } catch (err) {
        console.warn("Failed to load thread history:", err);
      } finally {
        syncing = false;
      }
    }

    // A run can outlive one SSE connection (a 61-minute run did): poll the
    // checkpointer so a dropped stream catches up on its own.
    lastEventAtRef.current = Date.now();
    if (lastLoadedRef.current !== currentSessionId) {
      syncFromServer({ force: true });
    }
    intervals.push(
      setInterval(() => {
        syncFromServer();
      }, SYNC_INTERVAL_MS)
    );

    // If the client has gone quiet for two minutes while a run is in
    // flight, the stream is dead — and the running flag itself may be stuck
    // true. Force a reconcile instead of waiting for a longer server list.
    intervals.push(
      setInterval(() => {
        if (isStale(lastEventAtRef.current, Date.now(), Boolean(ag.isRunning))) {
          lastEventAtRef.current = Date.now();
          syncFromServer({ force: true });
        }
      }, SYNC_INTERVAL_MS)
    );

    return () => {
      cancelled = true;
      for (const t of timers) clearTimeout(t);
      for (const t of intervals) clearInterval(t);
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
    const ag = agentRef.current;
    if (!ag) return;
    const messages = ag.state?.messages;
    if (!messages || messages.length < 2) return;

    // If this session already has a title, there is no title left to wait
    // for — but ``updated_at`` still moves with every turn, and the sidebar
    // renders it as a relative time. Refresh briefly so the list tracks the
    // activity instead of freezing at whatever it showed when the page
    // loaded. Bounded (a few polls) to avoid a permanent re-render loop.
    const current = sessions.find((s) => s.thread_id === currentSessionId);
    if (current?.name) {
      const batch = `${currentSessionId}:${messages.length}`;
      if (activityRefreshedForRef.current === batch) return;
      activityRefreshedForRef.current = batch;
      let ticks = 0;
      const tick = setInterval(() => {
        refreshSessions();
        if (++ticks >= 6) {
          clearInterval(tick);
          titleTimerIdsRef.current = [];
        }
      }, 5000);
      titleTimerIdsRef.current = [tick];
      return;
    }

    // Already polling for this session
    if (titleTimersScheduledRef.current === currentSessionId) return;

    // The auto-title middleware runs a background LLM call after the first
    // exchange and can land seconds to minutes later. One-shot early
    // timers fire before the title exists, and nothing refreshes after
    // them — leaving the sidebar stale until a manual reload. Poll every
    // 5s until the title appears (max 60s). Store timer IDs for cleanup
    // on session switch (in the effect above). We intentionally do NOT
    // return a cleanup function here — cleanups run when deps change
    // (e.g. sessions updates from the refreshSessions call), which would
    // cancel the poll before the title lands.
    titleTimersScheduledRef.current = currentSessionId;

    const interval = setInterval(() => {
      refreshSessions();
    }, 5000);
    const stop = setTimeout(() => {
      clearInterval(interval);
    }, 60000);

    titleTimerIdsRef.current = [interval, stop];
  }, [currentSessionId, sessions, refreshSessions, agent.state?.messages?.length]);

  if (authRequired) {
    return (
      <LoginGate
        onAuthenticated={(me) => {
          setUser(me);
          setAuthRequired(false);
          refreshSessions();
        }}
      />
    );
  }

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
            messageView={MESSAGE_VIEW}
            // Attachments disabled: the custom ChatLayout (children slot)
            // receives no attachment props from CopilotChat, so attached
            // files never appear in a queue and cannot be removed — a
            // dead-end paperclip. Re-enable when CopilotKit exposes the
            // attachment queue to custom layouts.
            input={{ disclaimer: () => null, className: "pb-6" }}
          >
            {(props) => {
              // Decide from `agent.messages`, not `agent.state.messages` and
              // not the render props. CopilotKit's `agent.messages` is the list
              // the transcript renders from and the one `setMessages` writes to
              // when a session's history is loaded; `agent.state.messages` is
              // undefined on a restored thread (measured: 119 rendered
              // messages, `state.messages` undefined), which is what put the
              // logo and tip on top of a full conversation. The render props
              // carry only messageView/input/scrollView/suggestionView.
              const transcript = (agent as { messages?: unknown[] }).messages;
              return (
                <ChatLayout
                  {...props}
                  emptyState={
                    shouldShowEmptyState(transcript) ? <EmptyChatState /> : null
                  }
                  mode={mode}
                  onModeChange={setMode}
                />
              );
            }}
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
      sidebarContent={<SessionList />}
      // Pinned above the footer: the monitor must not scroll away with the
      // sessions list, and its fixed height keeps the list's room stable.
      sidebarBottom={<SubAgentMonitor threadId={currentSessionId} />}
      sidebarFooter={
        // A reload, not a state reset: the session list, the CopilotKit
        // agent binding and the artifact panel are all scoped to the account
        // that just left, and stale per-user data must not survive the switch.
        <LogoutButton user={user} onLoggedOut={() => window.location.reload()} />
      }
      artifactContent={<ArtifactPanel sessionId={currentSessionId} />}
    />
  );
}
