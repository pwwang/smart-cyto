"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { SmartCytoLayout } from "@/components/smart-cyto-layout";
import { SubAgentMonitor } from "@/components/subagent-monitor";
import { SessionList } from "@/components/session-list";
import { ArchivedSessions } from "@/components/archived-sessions";
import { ArtifactPanel } from "@/components/artifact-panel";
import { LoginGate } from "@/components/auth/login-gate";
import { AccountFooter } from "@/components/auth/account-footer";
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
  AssistantMarkdown,
  AssistantMessageShell,
  UserMarkdown,
  UserMessageShell,
} from "@/components/message-content";
import { Spinner } from "@/components/ui/spinner";
import {
  EmptyChatState,
  shouldShowEmptyState,
} from "@/components/empty-chat-state";
import { isStale, shouldReplace, SYNC_INTERVAL_MS } from "@/lib/session-sync";

const MESSAGE_PAGE_LIMIT = 30;
const MAX_JUMP_PAGES = 40;
const COMPACTED_NOTICE =
  "Earlier messages were compacted; showing the most recent saved transcript.";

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
 * reproduced in the shells (src/components/message-content.tsx). The message
 * list is a flex column, and without the box the message's own elements become
 * flex items of it, which silently re-spaces the whole transcript.
 *
 * The markdown slots are overridden too: the transcript displays repo paths
 * relative and renders `@url:` image directives, without touching stored
 * messages — see src/lib/message-display.ts.
 *
 * Module-level so the object identity is stable across renders.
 */
const MESSAGE_VIEW = {
  userMessage: {
    messageRenderer: UserMarkdown,
    children: UserMessageShell,
  },
  assistantMessage: {
    markdownRenderer: AssistantMarkdown,
    children: AssistantMessageShell,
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
  // Mirror of lastLoadedRef as React state so the loading indicator swaps out
  // as soon as the session's initial page lands.
  const [loadedSessionId, setLoadedSessionId] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [, setNextBefore] = useState<string | null>(null);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const [compactedNotice, setCompactedNotice] = useState(false);
  const [userMessages, setUserMessages] = useState<Array<{ id: string; text: string }>>([]);
  const [scrollToId, setScrollToId] = useState<string | null>(null);
  const [jumpTargetId, setJumpTargetId] = useState<string | null>(null);
  const hasMoreRef = useRef(false);
  const nextBeforeRef = useRef<string | null>(null);
  const loadingEarlierRef = useRef(false);
  const pendingJumpRef = useRef<string | null>(null);
  const pendingAnchorJumpRef = useRef<string | null>(null);
  const hasLoadedEarlierRef = useRef(false);
  const currentSessionIdRef = useRef(currentSessionId);
  currentSessionIdRef.current = currentSessionId;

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

    // Reset per-session paging & compaction state on session switch
    if (lastLoadedRef.current !== currentSessionId) {
      hasLoadedEarlierRef.current = false;
      hasMoreRef.current = false;
      nextBeforeRef.current = null;
      loadingEarlierRef.current = false;
      pendingJumpRef.current = null;
      pendingAnchorJumpRef.current = null;
      setHasMore(false);
      setNextBefore(null);
      setLoadingEarlier(false);
      setCompactedNotice(false);
      setUserMessages([]);
      setScrollToId(null);
      setJumpTargetId(null);
    }

    // Fetch the newest page of the checkpointer's state and reconcile the
    // client with it. `force` replaces the client list whatever its length —
    // used for a session switch, and by the watchdog when the stream is
    // presumed dead. Otherwise only new/longer server messages win, so a live
    // stream (or already-prepended older pages) is never clobbered.
    async function syncFromServer({ force = false }: { force?: boolean } = {}) {
      if (syncing || cancelled) return;
      syncing = true;
      try {
        const res = await fetch(
          `/api/sessions/${currentSessionId}/state?limit=${MESSAGE_PAGE_LIMIT}`
        );
        if (!res.ok || cancelled) return;
        const {
          messages,
          user_messages,
          async_tasks,
          next_before,
          has_more,
          stale,
          summarized,
        } = await res.json();
        if (cancelled) return;

        const existing = (ag.messages ?? []) as Array<{ id?: string }>;
        const clientCount = existing.length;
        const serverMsgs = (Array.isArray(messages) ? messages : []) as Array<{
          id?: string;
        }>;
        const newestServerId = serverMsgs[serverMsgs.length - 1]?.id;
        const hasNewTail =
          Boolean(newestServerId) &&
          !existing.some((m) => m.id === newestServerId);

        if (serverMsgs.length > 0) {
          let nextList: Array<{ id?: string }> | null = null;
          if (!hasLoadedEarlierRef.current) {
            if (
              force ||
              shouldReplace(clientCount, serverMsgs.length) ||
              hasNewTail
            ) {
              nextList = serverMsgs;
            }
          } else if (force || hasNewTail) {
            // Preserve any older pages already prepended ahead of the newest page.
            const anchorId = serverMsgs[0]?.id;
            const anchorIdx = anchorId
              ? existing.findIndex((m) => m.id === anchorId)
              : -1;
            if (anchorIdx > 0) {
              nextList = [...existing.slice(0, anchorIdx), ...serverMsgs];
            } else {
              const seen = new Set(existing.map((m) => m.id).filter(Boolean));
              const appended = serverMsgs.filter(
                (m) => !m.id || !seen.has(m.id)
              );
              if (appended.length > 0) {
                nextList = [...existing, ...appended];
              }
            }
          }

          if (nextList) {
            ag.setMessages(nextList as Parameters<typeof ag.setMessages>[0]);
            // The CopilotKit runner replays compacted historic run events on
            // agent connect, which can replace the client message list with a
            // lossy version right after we set the correct one (runs recorded
            // before the corrected final snapshot was added). Re-assert the
            // correct list shortly after if it shrank — a longer list means a
            // new run has legitimately added messages.
            const asserted = nextList;
            const reassert = setTimeout(() => {
              if (!cancelled && (ag.messages?.length ?? 0) < asserted.length) {
                ag.setMessages(asserted as Parameters<typeof ag.setMessages>[0]);
              }
            }, 1500);
            timers.push(reassert);
          }
        }

        if (!hasLoadedEarlierRef.current) {
          const nextHasMore = Boolean(has_more);
          const nextCursor = typeof next_before === "string" ? next_before : null;
          hasMoreRef.current = nextHasMore;
          nextBeforeRef.current = nextCursor;
          setHasMore(nextHasMore);
          setNextBefore(nextCursor);
        }
        if (Array.isArray(user_messages)) {
          setUserMessages(user_messages);
        }
        if (stale || summarized) {
          setCompactedNotice(true);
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
          setLoadedSessionId(currentSessionId);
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

  const fetchEarlierPage = useCallback(
    async (
      sessionId: string,
      cursor: string
    ): Promise<{
      messages: Array<{ id?: string }>;
      nextBefore: string | null;
      hasMore: boolean;
    } | null> => {
      const ag = agentRef.current;
      if (!ag) return null;

      const res = await fetch(
        `/api/sessions/${sessionId}/state?limit=${MESSAGE_PAGE_LIMIT}&before=${encodeURIComponent(cursor)}`
      );
      if (!res.ok || currentSessionIdRef.current !== sessionId) return null;
      const { messages, user_messages, next_before, has_more, stale, summarized } =
        await res.json();
      if (currentSessionIdRef.current !== sessionId) return null;

      const older = (Array.isArray(messages) ? messages : []) as Array<{
        id?: string;
      }>;
      const existing = (ag.messages ?? []) as Array<{ id?: string }>;
      const seen = new Set(existing.map((m) => m.id).filter(Boolean));
      const fresh = older.filter((m) => !m.id || !seen.has(m.id));
      if (fresh.length > 0) {
        hasLoadedEarlierRef.current = true;
        ag.setMessages([
          ...fresh,
          ...existing,
        ] as Parameters<typeof ag.setMessages>[0]);
      }

      const nextHasMore = Boolean(has_more);
      const nextCursor = typeof next_before === "string" ? next_before : null;
      hasMoreRef.current = nextHasMore;
      nextBeforeRef.current = nextCursor;
      setHasMore(nextHasMore);
      setNextBefore(nextCursor);
      if (Array.isArray(user_messages)) {
        setUserMessages(user_messages);
      }
      if (stale || summarized) {
        setCompactedNotice(true);
      }

      return { messages: older, nextBefore: nextCursor, hasMore: nextHasMore };
    },
    []
  );

  const loadEarlierMessages = useCallback(async () => {
    const sessionId = currentSessionIdRef.current;
    const cursor = nextBeforeRef.current;
    if (!sessionId || !agentRef.current || !cursor || loadingEarlierRef.current) {
      return;
    }

    loadingEarlierRef.current = true;
    setLoadingEarlier(true);
    try {
      await fetchEarlierPage(sessionId, cursor);
    } catch (err) {
      console.warn("Failed to load earlier messages:", err);
    } finally {
      if (currentSessionIdRef.current === sessionId) {
        loadingEarlierRef.current = false;
        setLoadingEarlier(false);
      }
    }
  }, [fetchEarlierPage]);

  const loadUntilMessage = useCallback(
    async (targetId: string) => {
      const sessionId = currentSessionIdRef.current;
      const ag = agentRef.current;
      if (!sessionId || !ag) return;

      const hasMessage = () =>
        ((agentRef.current?.messages ?? []) as Array<{ id?: string }>).some(
          (m) => m.id === targetId
        );

      if (hasMessage()) {
        setScrollToId(targetId);
        return;
      }

      if (loadingEarlierRef.current) {
        pendingJumpRef.current = targetId;
        return;
      }

      loadingEarlierRef.current = true;
      setLoadingEarlier(true);
      setJumpTargetId(targetId);
      try {
        let pages = 0;
        while (
          !hasMessage() &&
          hasMoreRef.current &&
          nextBeforeRef.current &&
          pages < MAX_JUMP_PAGES
        ) {
          const cursor = nextBeforeRef.current;
          const result = await fetchEarlierPage(sessionId, cursor);
          if (!result || currentSessionIdRef.current !== sessionId) break;
          pages += 1;
          if (
            result.messages.some((m) => m.id === targetId) ||
            result.nextBefore === cursor
          ) {
            break;
          }
        }
      } catch (err) {
        console.warn("Failed to load target message:", err);
      } finally {
        if (currentSessionIdRef.current === sessionId) {
          setJumpTargetId(null);
          loadingEarlierRef.current = false;
          setLoadingEarlier(false);
          setScrollToId(targetId);
        }
      }
    },
    [fetchEarlierPage]
  );

  // Start a queued jump as soon as the in-flight load finishes.
  useEffect(() => {
    if (loadingEarlier) return;
    const pending = pendingJumpRef.current;
    if (!pending) return;
    pendingJumpRef.current = null;
    void loadUntilMessage(pending);
  }, [loadingEarlier, loadUntilMessage]);

  const flashAnchor = useCallback((el: HTMLElement) => {
    // Smooth scrolling is paused while the tab is hidden, so a jump started
    // just before switching tabs would land nowhere. Jump instantly then.
    const behavior: ScrollBehavior =
      document.visibilityState === "visible" ? "smooth" : "auto";
    el.scrollIntoView({ behavior, block: "center" });
    // Brief highlight pulse — the same one the subagent monitor used to apply.
    el.style.transition = "background-color 0.3s ease";
    const origBg = el.style.backgroundColor;
    el.style.backgroundColor = "var(--primary)";
    el.style.setProperty("--tw-bg-opacity", "0.15");
    setTimeout(() => {
      el.style.backgroundColor = origBg;
    }, 1500);
  }, []);

  // Scroll the transcript to a DOM anchor (a subagent's tool row), paging
  // earlier messages in until the anchor exists. Complements loadUntilMessage,
  // which only knows MESSAGE ids; transcript anchors live on tool rows that
  // may sit in the not-yet-loaded part of the history.
  const jumpToAnchor = useCallback(
    async (anchorId: string): Promise<boolean> => {
      const findAnchor = () => document.getElementById(anchorId);

      const existing = findAnchor();
      if (existing) {
        flashAnchor(existing);
        return true;
      }

      const sessionId = currentSessionIdRef.current;
      if (!sessionId || !agentRef.current) return false;

      // Never run two page loads at once — the settle effect below runs a
      // queued jump once the in-flight load finishes.
      if (loadingEarlierRef.current) {
        pendingAnchorJumpRef.current = anchorId;
        return false;
      }

      loadingEarlierRef.current = true;
      setLoadingEarlier(true);
      try {
        let pages = 0;
        while (
          !findAnchor() &&
          hasMoreRef.current &&
          nextBeforeRef.current &&
          pages < MAX_JUMP_PAGES
        ) {
          const cursor = nextBeforeRef.current;
          const result = await fetchEarlierPage(sessionId, cursor);
          if (!result || currentSessionIdRef.current !== sessionId) break;
          pages += 1;
          // Let React commit the prepended page before re-checking the DOM.
          // A timer, not requestAnimationFrame: rAF never fires in a hidden
          // tab, which would hang a jump the user started before switching
          // tabs and leave loadingEarlierRef stuck true.
          await new Promise<void>((resolve) =>
            setTimeout(() => resolve(), 16)
          );
          // A page that did not advance the cursor would loop forever.
          if (result.nextBefore === cursor && !findAnchor()) break;
        }

        const el = findAnchor();
        if (!el) return false;
        flashAnchor(el);
        // A page committed after this scroll shifts the transcript down by its
        // own height, so re-assert once the layout has settled.
        window.setTimeout(() => {
          const again = findAnchor();
          if (again) flashAnchor(again);
        }, 300);
        return true;
      } catch (err) {
        console.warn("Failed to jump to anchor:", err);
        return false;
      } finally {
        if (currentSessionIdRef.current === sessionId) {
          loadingEarlierRef.current = false;
          setLoadingEarlier(false);
        }
      }
    },
    [fetchEarlierPage, flashAnchor]
  );

  // Start a queued anchor jump as soon as the in-flight load finishes.
  useEffect(() => {
    if (loadingEarlier) return;
    const pending = pendingAnchorJumpRef.current;
    if (!pending) return;
    pendingAnchorJumpRef.current = null;
    void jumpToAnchor(pending);
  }, [loadingEarlier, jumpToAnchor]);

  const handleScrollToHandled = useCallback(() => setScrollToId(null), []);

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
              const loaded = loadedSessionId === currentSessionId;
              return (
                <ChatLayout
                  {...props}
                  emptyState={
                    !loaded ? (
                      <div
                        role="status"
                        aria-live="polite"
                        className="flex items-center gap-2 text-sm text-stone-400"
                      >
                        <Spinner size="sm" />
                        <span>Loading messages…</span>
                      </div>
                    ) : shouldShowEmptyState(transcript) ? (
                      <EmptyChatState />
                    ) : null
                  }
                  mode={mode}
                  onModeChange={setMode}
                  hasMore={hasMore}
                  loadingEarlier={loadingEarlier}
                  onLoadEarlier={loadEarlierMessages}
                  notice={compactedNotice ? COMPACTED_NOTICE : null}
                  userMessages={userMessages}
                  stickyEnabled={loaded}
                  loadingTargetId={jumpTargetId}
                  onJumpToRequest={loadUntilMessage}
                  scrollToId={scrollToId}
                  onScrollToHandled={handleScrollToHandled}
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
      // Pinned above the footer: neither section must scroll away with the
      // sessions list, and their fixed heights keep the list's room stable.
      sidebarBottom={
        <>
          <ArchivedSessions />
          <SubAgentMonitor
            threadId={currentSessionId}
            onJumpToAnchor={jumpToAnchor}
          />
        </>
      }
      sidebarFooter={
        // A reload, not a state reset: the session list, the CopilotKit
        // agent binding and the artifact panel are all scoped to the account
        // that just left, and stale per-user data must not survive the switch.
        <AccountFooter user={user} onLoggedOut={() => window.location.reload()} />
      }
      artifactContent={<ArtifactPanel sessionId={currentSessionId} />}
    />
  );
}
