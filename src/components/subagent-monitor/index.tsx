"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { useAgent, UseAgentUpdate } from "@copilotkit/react-core/v2";
import { X, ChevronRight, Anchor } from "lucide-react";
import { Spinner } from "@/components/ui/spinner";
import { Streamdown } from "streamdown";

interface AsyncTask {
  task_id: string;
  agent_name: string;
  thread_id: string;
  run_id: string;
  status: string;
  created_at: string;
  last_checked_at?: string;
  last_updated_at?: string;
}

interface AGUIMessage {
  id: string;
  role: string;
  content: string;
  toolCalls?: Array<{
    id: string;
    type: string;
    function: { name: string; arguments: string };
  }>;
  toolCallId?: string;
}

const POLL_INTERVAL = 3000;

// Graph keys from agent/langgraph.json. A subagent task's agent_name is the
// graph id, which the result route needs to re-register a thread whose
// LangGraph registry entry was lost (see /api/subagent-result).
const SUBAGENT_GRAPH_IDS = new Set([
  "sampletable_agent",
  "preprocessing_agent",
  "clustering_agent",
  "celltype_annotation",
  "differential_agent",
  "mutate_agent",
  "insights_agent",
  "suggest_agent",
]);

function elapsed(iso: string): string {
  const ms = Date.now() - new Date(iso).getTime();
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m ago`;
}

function statusColor(status: string): string {
  switch (status) {
    case "running":
      return "bg-yellow-500";
    case "success":
    case "completed":
      return "bg-green-500";
    case "error":
      return "bg-red-500";
    case "pending":
      return "bg-blue-400";
    default:
      return "bg-gray-400";
  }
}

function statusLabel(status: string): string {
  switch (status) {
    case "pending":
      return "Pending";
    case "running":
      return "Running";
    case "success":
    case "completed":
      return "Done";
    case "error":
      return "Error";
    case "cancelled":
      return "Cancelled";
    default:
      return status;
  }
}

function isTerminal(status: string): boolean {
  return status !== "running" && status !== "pending";
}

function MessageBubble({ msg }: { msg: AGUIMessage }) {
  switch (msg.role) {
    case "user":
      return (
        <div className="flex justify-end">
          <div className="max-w-[80%] rounded-lg px-3 py-1.5 bg-stone-100 dark:bg-stone-800 text-sm text-stone-700 dark:text-stone-300">
            <Streamdown>{msg.content}</Streamdown>
          </div>
        </div>
      );
    case "assistant":
      return (
        <div className="text-sm text-stone-700 dark:text-stone-300 prose dark:prose-invert max-w-none [&_h1]:text-sm [&_h2]:text-xs [&_h3]:text-xs [&_h4]:text-xs [&_p]:text-sm [&_li]:text-sm [&_th]:text-sm [&_td]:text-sm [&_pre]:text-xs [&_code]:text-xs [&_blockquote]:text-sm">
          <Streamdown>{msg.content}</Streamdown>
        </div>
      );
    case "tool":
      return (
        <div className="text-xs text-stone-500 dark:text-stone-400 whitespace-pre-wrap break-words bg-stone-50 dark:bg-stone-800/50 rounded px-2 py-1 max-h-32 overflow-y-auto">
          {msg.content}
        </div>
      );
    default:
      return null;
  }
}

interface SubAgentMonitorProps {
  /** The current session's thread ID. Must be passed to useAgent() so we
   * get the per-thread agent clone rather than the shared registry agent
   * (which only reflects the last run on any thread). */
  threadId?: string | null;
  /** Page the transcript back until the anchor exists, then scroll to it. */
  onJumpToAnchor?: (anchorId: string) => Promise<boolean> | boolean | void;
}

export function SubAgentMonitor({
  threadId,
  onJumpToAnchor,
}: SubAgentMonitorProps) {
  // CopilotKit 1.71 narrowed useAgent's contract: a bare `threadId` is no
  // longer accepted, and the thread-scoped shape registers a PRIVATE agent
  // instance that the chat does not run on — this panel would then read a
  // state nobody writes. We bind to the shared registry instance instead,
  // which is the one CopilotChat runs on, so agent.state below keeps
  // reflecting the current thread. `threadId` is kept as the session
  // identity this panel is mounted for (and by its callers/tests).
  const { agent } = useAgent({
    updates: [UseAgentUpdate.OnStateChanged],
  });
  const [collapsed, setCollapsed] = useState(false);
  const [polledStatuses, setPolledStatuses] = useState<
    Record<string, string>
  >({});
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // Popup state
  const [selectedTask, setSelectedTask] = useState<{
    task_id: string;
    agent_name: string;
    thread_id: string;
    status: string;
  } | null>(null);
  const [taskMessages, setTaskMessages] = useState<AGUIMessage[] | null>(null);
  const [loadingResult, setLoadingResult] = useState(false);
  const [resultError, setResultError] = useState<string | null>(null);

  const agentTasks: Record<string, AsyncTask> =
    (agent.state?.async_tasks as Record<string, AsyncTask>) ?? {};

  // agent.state is already scoped to the current thread via CopilotChat's
  // threadId prop — no need to filter by thread_id again.
  // Subagent tasks have their own sub-thread IDs, so filtering by the
  // parent thread ID would incorrectly exclude all tasks.
  const entries = Object.entries(agentTasks);

  // Merge polled statuses into tasks — polled status takes precedence
  // since it's fresher than agent state between model calls
  const tasks: [string, AsyncTask][] = entries.map(
    ([id, task]) => {
      const live = polledStatuses[id];
      return [id, live ? { ...task, status: live } : task] as [
        string,
        AsyncTask,
      ];
    },
  );

  const runningTasks = tasks.filter(([, t]) => !isTerminal(t.status));

  // Keep a ref to the latest non-terminal tasks so the poll interval always
  // sends current data, avoiding stale closures when tasks change.
  const runningTasksRef = useRef(runningTasks);
  runningTasksRef.current = runningTasks;

  // Which `subagent-*` transcript anchors are rendered right now. Anchors in
  // the unloaded (paged) part of the transcript are absent from the DOM, so
  // the dimmed/idle styling is refreshed on each poll tick.
  const [loadedAnchors, setLoadedAnchors] = useState<Set<string>>(new Set());
  const tasksRef = useRef(tasks);
  tasksRef.current = tasks;

  const refreshLoadedAnchors = useCallback(() => {
    const next = new Set<string>();
    for (const [, task] of tasksRef.current) {
      const id = `subagent-${task.thread_id}`;
      if (document.getElementById(id)) next.add(id);
    }
    setLoadedAnchors((prev) => {
      if (prev.size === next.size && Array.from(next).every((id) => prev.has(id))) {
        return prev;
      }
      return next;
    });
  }, []);

  const taskSignature = tasks.map(([, t]) => t.thread_id).join("|");
  useEffect(() => {
    refreshLoadedAnchors();
    const timer = setInterval(refreshLoadedAnchors, POLL_INTERVAL);
    return () => clearInterval(timer);
  }, [refreshLoadedAnchors, taskSignature]);

  // Poll for status updates while any task is non-terminal
  useEffect(() => {
    if (runningTasks.length === 0) {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
      return;
    }

    const poll = async () => {
      const current = runningTasksRef.current;
      if (current.length === 0) return;

      try {
        const res = await fetch("/api/subagent-status", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ tasks: current.map(([id, t]) => ({
            task_id: id,
            thread_id: t.thread_id,
            run_id: t.run_id,
          })) }),
        });
        if (res.ok) {
          const { statuses } = await res.json();
          if (statuses && Object.keys(statuses).length > 0) {
            setPolledStatuses((prev) => ({ ...prev, ...statuses }));
          }
        } else {
          console.warn(
            `SubAgentMonitor poll returned ${res.status} ${res.statusText}`
          );
        }
      } catch (err) {
        console.warn("SubAgentMonitor poll failed:", err);
      }
    };

    // Poll immediately on first detection, then every POLL_INTERVAL
    poll();
    pollRef.current = setInterval(poll, POLL_INTERVAL);
    return () => {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [runningTasks.length]);

  // Close popup on Escape
  useEffect(() => {
    if (!selectedTask) return;
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") closePopup();
    }
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [selectedTask]);

  const runningCount = tasks.filter(([, t]) => t.status === "running").length;

  async function handleTaskClick(task: AsyncTask) {
    if (!isTerminal(task.status)) return;

    setSelectedTask({
      task_id: task.task_id,
      agent_name: task.agent_name,
      thread_id: task.thread_id,
      status: task.status,
    });
    setTaskMessages(null);
    setResultError(null);
    setLoadingResult(true);

    try {
      const graphId = SUBAGENT_GRAPH_IDS.has(task.agent_name)
        ? task.agent_name
        : undefined;
      const res = await fetch("/api/subagent-result", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          thread_id: task.thread_id,
          ...(graphId ? { graph_id: graphId } : {}),
        }),
      });
      if (res.ok) {
        const data = await res.json();
        setTaskMessages(data.messages ?? []);
      } else {
        const data = await res.json().catch(() => ({}));
        setResultError(data.error || `Request failed (${res.status})`);
      }
    } catch (err) {
      setResultError(
        err instanceof Error ? err.message : "Failed to fetch subagent results"
      );
    } finally {
      setLoadingResult(false);
    }
  }

  function closePopup() {
    setSelectedTask(null);
    setTaskMessages(null);
    setResultError(null);
  }

  async function scrollToChat(task: AsyncTask) {
    const anchorId = `subagent-${task.thread_id}`;

    if (onJumpToAnchor) {
      // The transcript may not have paged far enough for the anchor to exist;
      // the page owns that paging (it holds the cursor and the message list).
      await onJumpToAnchor(anchorId);
      refreshLoadedAnchors();
      return;
    }

    // Fallback when no pager is wired: only scroll if already rendered.
    const el = document.getElementById(anchorId);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
      // Brief highlight pulse
      el.style.transition = "background-color 0.3s ease";
      const origBg = el.style.backgroundColor;
      el.style.backgroundColor = "var(--primary)";
      el.style.setProperty("--tw-bg-opacity", "0.15");
      setTimeout(() => {
        el.style.backgroundColor = origBg;
      }, 1500);
    }
  }

  return (
    <div className="border-t border-[var(--border)]">
      <button
        onClick={() => setCollapsed(!collapsed)}
        className="w-full flex items-center gap-2 px-4 py-2 text-sm font-medium text-stone-600 dark:text-stone-400 hover:bg-stone-100 dark:hover:bg-stone-800 transition-colors"
      >
        <svg
          className={`w-3 h-3 transition-transform ${collapsed ? "" : "rotate-90"}`}
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M9 5l7 7-7 7"
          />
        </svg>
        Async SubAgents
        {runningCount > 0 && (
          <span className="ml-1 px-1.5 py-0.5 text-xs rounded-full bg-yellow-100 dark:bg-yellow-900/40 text-yellow-700 dark:text-yellow-400">
            {runningCount} running
          </span>
        )}
        <span className="ml-auto text-xs text-stone-400">
          {tasks.length} total
        </span>
      </button>

      {!collapsed && (
        <div className="h-40 overflow-y-auto">
          {tasks.length === 0 ? (
            <p className="px-4 py-3 text-xs text-stone-400 dark:text-stone-500">
              No active subagents
            </p>
          ) : (
            tasks.map(([taskId, task]) => {
              const terminal = isTerminal(task.status);
              const anchorId = `subagent-${task.thread_id}`;
              const anchorLoaded = loadedAnchors.has(anchorId);
              return (
                <div
                  key={taskId}
                  onClick={() => handleTaskClick(task)}
                  className={`flex items-center gap-3 px-4 py-2 text-sm border-t border-stone-200 dark:border-stone-800 ${
                    terminal
                      ? "cursor-pointer hover:bg-stone-100 dark:hover:bg-stone-800 transition-colors"
                      : ""
                  }`}
                  title={
                    terminal ? "Click to view results" : undefined
                  }
                >
                  <span
                    className={`w-2 h-2 rounded-full shrink-0 ${statusColor(task.status)}`}
                  />
                  <span
                    className={`font-medium truncate ${
                      anchorLoaded
                        ? "text-stone-700 dark:text-stone-300"
                        : "text-stone-400 dark:text-stone-500"
                    }`}
                  >
                    {task.agent_name}
                  </span>
                  <span className="text-xs text-stone-500 dark:text-stone-400 shrink-0">
                    {statusLabel(task.status)}
                  </span>
                  <span className="ml-auto text-xs text-stone-400 dark:text-stone-500 shrink-0 flex items-center gap-1">
                    {elapsed(task.created_at)}
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        void scrollToChat(task);
                      }}
                      className="p-0.5 rounded hover:bg-stone-200 dark:hover:bg-stone-700 transition-colors cursor-pointer"
                      title={
                        anchorLoaded
                          ? "Scroll to chat"
                          : "Not loaded yet — click to load and scroll"
                      }
                    >
                      <Anchor className="w-3 h-3" />
                    </button>
                    {terminal && (
                      <ChevronRight className="w-3 h-3" />
                    )}
                  </span>
                </div>
              );
            })
          )}
        </div>
      )}

      {/* Results Popup */}
      {selectedTask && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center pt-[10vh]"
          onClick={(e) => {
            if (e.target === e.currentTarget) closePopup();
          }}
        >
          {/* Backdrop */}
          <div className="absolute inset-0 bg-black/40 dark:bg-black/60" />

          {/* Popup card */}
          <div className="relative w-full max-w-2xl max-h-[75vh] flex flex-col bg-white dark:bg-stone-900 rounded-xl shadow-2xl border border-stone-200 dark:border-stone-700">
            {/* Header */}
            <div className="flex items-center gap-3 px-6 py-4 border-b border-stone-200 dark:border-stone-700 shrink-0">
              <span
                className={`w-2.5 h-2.5 rounded-full shrink-0 ${statusColor(selectedTask.status)}`}
              />
              <h3 className="text-sm font-semibold text-stone-800 dark:text-stone-200 truncate flex-1">
                {selectedTask.agent_name}
              </h3>
              <span className="text-xs text-stone-500 dark:text-stone-400 shrink-0">
                {statusLabel(selectedTask.status)}
              </span>
              <button
                onClick={closePopup}
                className="p-1 rounded hover:bg-stone-100 dark:hover:bg-stone-800 transition-colors shrink-0 cursor-pointer"
              >
                <X className="w-4 h-4 text-stone-500" />
              </button>
            </div>

            {/* Body */}
            <div className="flex-1 overflow-y-auto px-4 py-3 min-h-0">
              {loadingResult ? (
                <div className="flex items-center justify-center py-12">
                  <Spinner size="md" />
                </div>
              ) : resultError ? (
                <div className="flex items-center justify-center py-8">
                  <p className="text-sm text-red-500 dark:text-red-400">
                    {resultError}
                  </p>
                </div>
              ) : taskMessages && taskMessages.length > 0 ? (
                <div className="space-y-4">
                  {/* Collapse all but the last message */}
                  {taskMessages.length > 1 && (
                    <details className="group">
                      <summary className="cursor-pointer list-none text-xs text-stone-400 dark:text-stone-500 hover:text-stone-600 dark:hover:text-stone-300 transition-colors flex items-center gap-1">
                        <svg
                          className="w-3 h-3 transition-transform group-open:rotate-90"
                          fill="none"
                          stroke="currentColor"
                          viewBox="0 0 24 24"
                        >
                          <path
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            strokeWidth={2}
                            d="M9 5l7 7-7 7"
                          />
                        </svg>
                        {taskMessages.length - 1} earlier message{taskMessages.length > 2 ? "s" : ""}
                      </summary>
                      <div className="mt-2 space-y-4">
                        {taskMessages.slice(0, -1).map((msg) => (
                          <MessageBubble key={msg.id} msg={msg} />
                        ))}
                      </div>
                    </details>
                  )}
                  {/* Last message — always visible */}
                  <MessageBubble msg={taskMessages[taskMessages.length - 1]} />
                </div>
              ) : (
                <div className="flex items-center justify-center py-8">
                  <p className="text-sm text-stone-400 dark:text-stone-500">
                    No messages found
                  </p>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
