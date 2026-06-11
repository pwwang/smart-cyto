"use client";

import { useState, useEffect, useRef } from "react";
import { useAgent, UseAgentUpdate } from "@copilotkit/react-core/v2";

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

const POLL_INTERVAL = 3000;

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

interface SubAgentMonitorProps {
  /** The current session's thread ID. Must be passed to useAgent() so we
   * get the per-thread agent clone rather than the shared registry agent
   * (which only reflects the last run on any thread). */
  threadId?: string | null;
}

export function SubAgentMonitor({ threadId }: SubAgentMonitorProps) {
  const { agent } = useAgent({
    threadId: threadId ?? undefined,
    updates: [UseAgentUpdate.OnStateChanged],
  });
  const [collapsed, setCollapsed] = useState(false);
  const [polledStatuses, setPolledStatuses] = useState<
    Record<string, string>
  >({});
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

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

  const runningCount = tasks.filter(([, t]) => t.status === "running").length;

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
        <div className="max-h-64 overflow-y-auto">
          {tasks.length === 0 ? (
            <p className="px-4 py-3 text-xs text-stone-400 dark:text-stone-500">
              No active subagents
            </p>
          ) : (
            tasks.map(([taskId, task]) => (
              <div
                key={taskId}
                className="flex items-center gap-3 px-4 py-2 text-sm border-t border-stone-200 dark:border-stone-800"
              >
                <span
                  className={`w-2 h-2 rounded-full shrink-0 ${statusColor(task.status)}`}
                />
                <span className="font-medium text-stone-700 dark:text-stone-300 truncate">
                  {task.agent_name}
                </span>
                <span className="text-xs text-stone-500 dark:text-stone-400 shrink-0">
                  {statusLabel(task.status)}
                </span>
                <span className="ml-auto text-xs text-stone-400 dark:text-stone-500 shrink-0">
                  {elapsed(task.created_at)}
                </span>
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
