import { NextRequest, NextResponse } from "next/server";
import { getAgentUrl } from "@/lib/agent-url";
import { forwardAuthHeaders } from "@/lib/auth";

/**
 * Convert a LangChain-format message (from LangGraph checkpoint state) to
 * AG-UI format suitable for CopilotChat display.
 */
function langChainToAGUIMessage(msg: Record<string, unknown>): Record<string, unknown> {
  let content = "";
  if (typeof msg.content === "string") {
    content = msg.content;
  } else if (Array.isArray(msg.content)) {
    content = (msg.content as Array<Record<string, unknown>>)
      .filter((c) => c.type === "text")
      .map((c) => String(c.text ?? ""))
      .join("");
  }

  const base = { id: msg.id as string, content };

  switch (msg.type) {
    case "human":
      return { ...base, role: "user" };
    case "ai":
      return {
        ...base,
        role: "assistant",
        toolCalls: ((msg.tool_calls as Array<Record<string, unknown>>) || []).map(
          (tc) => ({
            id: tc.id,
            type: "function",
            function: {
              name: tc.name,
              arguments:
                typeof tc.args === "string"
                  ? tc.args
                  : JSON.stringify(tc.args),
            },
          })
        ),
      };
    case "system":
      return { ...base, role: "system" };
    case "tool":
      return {
        ...base,
        role: "tool",
        toolCallId: msg.tool_call_id as string,
      };
    default:
      return { ...base, role: "user" };
  }
}

/**
 * Session CRUD backed by the SQLite checkpointer's sessions table.
 *
 * The LangGraph Platform's /threads endpoints store metadata in an in-memory
 * store that can lose data on restart.  We now persist session metadata in the
 * same SQLite database as the checkpointer, exposed via a custom FastAPI app
 * mounted at /sessions on the agent server.
 *
 * Mapping:
 *   GET    /api/sessions                  -> GET  /sessions           (SQLite, primary)
 *                                          + POST /threads/search     (platform, fallback)
 *   POST   /api/sessions                  -> POST /sessions + POST /threads
 *   GET    /api/sessions/[id]             -> GET  /sessions/[id]      (SQLite)
 *   GET    /api/sessions/[id]/state       -> GET  /threads/[id]/state (platform — checkpointer)
 *   PATCH  /api/sessions/[id]             -> PATCH /sessions/[id]     (SQLite)
 *   DELETE /api/sessions/[id]             -> DELETE /sessions/[id] + DELETE /threads/[id]
 */

async function proxyToAgent(
  path: string,
  options: RequestInit = {},
  authHeaders: Record<string, string> = {}
) {
  const url = `${getAgentUrl()}${path}`;
  const res = await fetch(url, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...authHeaders,
      ...options.headers,
    },
  });
  return res;
}

/**
 * Fetch a thread's state, repairing a missing dev-server registry entry.
 *
 * The LangGraph dev server's thread registry is process-local, so a thread
 * seeded or created by another server (or before a restart) can have
 * checkpoints in the shared SQLite store with no registry entry. Its
 * `/threads/{id}/state` then answers 404 even though the transcript exists.
 * `POST /threads` with the same id registers it — checkpoints are untouched —
 * so retry the state call exactly once.
 *
 * A 404 alone does not mean the thread exists: `POST /threads` would happily
 * conjure a registry entry for an id that never had a session, turning an
 * unknown id into an empty 200 transcript. So register only after
 * `GET /sessions/{id}` confirms a real session row. Only a 404 from the state
 * call triggers any of this; any other failure (and a failed probe, POST or
 * retry) is returned as-is.
 */
export async function fetchThreadState(
  threadId: string,
  authHeaders: Record<string, string> = {}
): Promise<Response> {
  const path = `/threads/${threadId}/state`;
  const first = await proxyToAgent(path, {}, authHeaders);
  if (first.status !== 404) return first;

  const session = await proxyToAgent(`/sessions/${threadId}`, {}, authHeaders);
  if (!session.ok) return first;

  const registered = await proxyToAgent(
    "/threads",
    {
      method: "POST",
      body: JSON.stringify({ thread_id: threadId }),
    },
    authHeaders
  );
  if (!registered.ok) return first;

  const retry = await proxyToAgent(path, {}, authHeaders);
  return retry.ok ? retry : first;
}

/** Extract a clean session object from a LangGraph thread */
function threadToSession(thread: Record<string, unknown>) {
  const metadata = (thread.metadata as Record<string, unknown>) || {};
  return {
    thread_id: thread.thread_id as string,
    name: (metadata.name as string) || null,
    created_at: thread.created_at as string,
    updated_at: thread.updated_at as string,
  };
}

export async function GET(req: NextRequest) {
  try {
    const authHeaders = forwardAuthHeaders(req);
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");
    const searchParams = req.nextUrl.searchParams;

    if (slug) {
      // GET /api/sessions/{id}/state -> GET /threads/{id}/state
      if (slug.endsWith("/state")) {
        const threadId = slug.replace("/state", "");
        const stateRes = await fetchThreadState(threadId, authHeaders);
        if (!stateRes.ok) {
          return NextResponse.json(
            { error: "Failed to fetch thread state" },
            { status: stateRes.status }
          );
        }
        const state = await stateRes.json();
        const rawMessages = state?.values?.messages ?? [];
        const asyncTasks = state?.values?.async_tasks ?? {};
        const messages = rawMessages
          .filter((m: Record<string, unknown>) => m.type !== "system")
          .map(langChainToAGUIMessage);
        return NextResponse.json({ messages, async_tasks: asyncTasks });
      }

      // GET /api/sessions/{id} -> GET /sessions/{id} (SQLite)
      const res = await proxyToAgent(`/sessions/${slug}`, {}, authHeaders);
      if (res.ok) {
        const session = await res.json();
        return NextResponse.json(session);
      }
      if (res.status === 401) {
        return NextResponse.json({ error: "Authentication required" }, { status: 401 });
      }
      // Fall back to platform /threads for threads created before this fix
      const threadRes = await proxyToAgent(`/threads/${slug}`, {}, authHeaders);
      if (!threadRes.ok) {
        return NextResponse.json(
          { error: "Session not found" },
          { status: threadRes.status }
        );
      }
      const thread = await threadRes.json();
      return NextResponse.json(threadToSession(thread));
    } else {
      // GET /api/sessions -> list from SQLite, with platform fallback
      const limit = parseInt(searchParams.get("limit") || "10");
      const offset = parseInt(searchParams.get("offset") || "0");

      // Primary: SQLite-backed /sessions endpoint
      const sqliteRes = await proxyToAgent(
        `/sessions?limit=${limit}&offset=${offset}`,
        {},
        authHeaders
      );
      if (sqliteRes.status === 401) {
        return NextResponse.json({ error: "Authentication required" }, { status: 401 });
      }

      let sessions: Array<Record<string, unknown>> = [];
      const seenThreadIds = new Set<string>();
      // Every thread the platform knows about, whether or not it survives the
      // filters below. A session row missing from this set has no thread left
      // — its transcript cannot be loaded, only its artifacts shown.
      const threadIds = new Set<string>();

      if (sqliteRes.ok) {
        const sqliteSessions = await sqliteRes.json();
        for (const s of sqliteSessions) {
          seenThreadIds.add(s.thread_id as string);
          sessions.push(s);
        }
      }

      // Only backfill untitled/legacy platform threads when unauthenticated
      // (local mode); authenticated users strictly see their own SQLite rows,
      // while still checking thread_exists against the platform set.
      const isAuthenticated = Boolean(
        authHeaders.authorization || authHeaders.cookie?.includes("sc_session=")
      );

      // Fallback: platform /threads/search for thread_exists (and local backfill)
      try {
        const platformRes = await proxyToAgent("/threads/search", {
          method: "POST",
          body: JSON.stringify({
            // Wide enough that an old thread falls inside the first page —
            // past it, a live thread would be misread as dangling.
            limit: Math.max(limit, 200),
            offset: 0,
            sort_by: "updated_at",
            sort_order: "desc",
          }),
        }, authHeaders);
        if (platformRes.ok) {
          const threads = await platformRes.json();
          // Collected before any filtering: existence is a property of the
          // thread, not of whether it belongs in this listing.
          for (const t of Array.isArray(threads) ? threads : []) {
            if (t.thread_id) threadIds.add(t.thread_id as string);
          }
          if (!isAuthenticated) {
            const platformThreads = (Array.isArray(threads) ? threads : []).filter(
              (t: Record<string, unknown>) => {
                const metadata = (t.metadata as Record<string, unknown>) || {};
                const graphId = metadata.graph_id;
                return !graphId || graphId === "main_agent";
              }
            );

            // Filter out suggestion threads
            const SUGGESTION_MARKER = "Suggest what the user could say next";
            const suggestionIds = new Set<string>();

            for (const t of platformThreads) {
              const tid = t.thread_id as string;
              if (seenThreadIds.has(tid)) continue; // already have this one
              const metadata = (t.metadata as Record<string, unknown>) || {};
              if (metadata.name) {
                // Titled threads from platform that aren't in SQLite yet:
                // backfill into sessions table
                sessions.push(threadToSession(t));
                seenThreadIds.add(tid);
                continue;
              }
              // Check for suggestion threads
              try {
                const stateRes = await proxyToAgent(`/threads/${tid}/state`, {}, authHeaders);
                if (stateRes.ok) {
                  const state = await stateRes.json();
                  const messages = (state?.values?.messages ?? []) as Array<
                    Record<string, unknown>
                  >;
                  const firstHuman = messages.find(
                    (m) =>
                      m.type === "human" && typeof m.content === "string"
                  );
                  if (
                    firstHuman &&
                    (firstHuman.content as string).startsWith(SUGGESTION_MARKER)
                  ) {
                    suggestionIds.add(tid);
                    continue;
                  }
                }
              } catch {
                // Can't check — include it
              }
              sessions.push(threadToSession(t));
              seenThreadIds.add(tid);
            }

            // Clean up suggestion threads
            for (const tid of suggestionIds) {
              proxyToAgent(`/threads/${tid}`, { method: "DELETE" }, authHeaders).catch(() => {});
            }
          }
        }
      } catch {
        // Platform fallback failed — that's OK, SQLite sessions are primary
      }

      // Label rows only when the platform actually answered. With `threadIds`
      // empty because the call failed, every row would be marked dangling and
      // the sidebar would hide sessions it merely could not verify; leaving
      // them unlabelled keeps the old timestamp rule in charge instead.
      if (threadIds.size > 0) {
        // Rows from the platform fallback are in the set by construction, so
        // this one pass labels both sources.
        for (const s of sessions) {
          s.thread_exists = threadIds.has(s.thread_id as string);
        }
      }

      // Sort by updated_at desc and apply limit/offset
      sessions.sort((a, b) => {
        const au = (a.updated_at as string) || "";
        const bu = (b.updated_at as string) || "";
        return bu.localeCompare(au);
      });
      const paged = sessions.slice(offset, offset + limit);

      return NextResponse.json(paged);
    }
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}

export async function POST(req: NextRequest) {
  try {
    const authHeaders = forwardAuthHeaders(req);
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");
    const body = await req.json().catch(() => ({}));

    if (slug) {
      return NextResponse.json({ error: "Not found" }, { status: 404 });
    } else {
      // Create thread in the platform (needed for agent runs)
      const platformRes = await proxyToAgent("/threads", {
        method: "POST",
        body: JSON.stringify({
          metadata: body.metadata || {},
        }),
      }, authHeaders);
      if (!platformRes.ok) {
        return NextResponse.json(
          { error: "Failed to create session" },
          { status: platformRes.status }
        );
      }
      const thread = await platformRes.json();

      // Stamp ownership in SQLite before returning
      const sessionBody: Record<string, unknown> = { thread_id: thread.thread_id };
      if (body.metadata?.name) {
        sessionBody.name = body.metadata.name;
      }
      const sessionRes = await proxyToAgent("/sessions", {
        method: "POST",
        body: JSON.stringify(sessionBody),
      }, authHeaders);
      if (sessionRes.status === 401) {
        return NextResponse.json({ error: "Authentication required" }, { status: 401 });
      }

      return NextResponse.json(threadToSession(thread));
    }
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}

export async function PATCH(req: NextRequest) {
  try {
    const authHeaders = forwardAuthHeaders(req);
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");

    if (!slug) {
      return NextResponse.json(
        { error: "Session ID required" },
        { status: 400 }
      );
    }

    const body = await req.json();
    const name = body.name !== undefined ? body.name
      : (body.metadata as Record<string, unknown>)?.name;

    // Update our SQLite sessions table
    const res = await proxyToAgent(`/sessions/${slug}`, {
      method: "PATCH",
      body: JSON.stringify(name !== undefined ? { name } : {}),
    }, authHeaders);

    if (!res.ok) {
      return NextResponse.json(
        { error: "Failed to update session" },
        { status: res.status }
      );
    }

    const session = await res.json();
    return NextResponse.json(session);
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}

export async function DELETE(req: NextRequest) {
  try {
    const authHeaders = forwardAuthHeaders(req);
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");

    if (!slug) {
      return NextResponse.json(
        { error: "Session ID required" },
        { status: 400 }
      );
    }

    // Verify ownership before cancelling any runs or deleting the thread.
    const checkRes = await proxyToAgent(`/sessions/${slug}`, {}, authHeaders);
    if (checkRes.status === 401 || checkRes.status === 404) {
      return NextResponse.json(
        { error: checkRes.status === 401 ? "Authentication required" : "Session not found" },
        { status: checkRes.status }
      );
    }

    // ── Cancel all running runs before deleting the thread ──────────────
    // Without this, async subagents (which run on their own thread_ids)
    // continue executing even after the parent session is gone.

    // 1. Cancel subagent runs tracked in the parent thread's state.
    try {
      const stateRes = await proxyToAgent(`/threads/${slug}/state`, {}, authHeaders);
      if (stateRes.ok) {
        const state = await stateRes.json();
        const asyncTasks: Record<string, Record<string, unknown>> =
          state?.values?.async_tasks ?? {};
        const cancels: Promise<unknown>[] = [];
        for (const task of Object.values(asyncTasks)) {
          if (task.status === "running" || task.status === "pending") {
            cancels.push(
              proxyToAgent(
                `/threads/${task.thread_id}/runs/${task.run_id}/cancel`,
                { method: "POST" },
                authHeaders
              ).catch(() => {}) // best-effort — don't block delete on failure
            );
          }
        }
        // Fire all cancels concurrently
        if (cancels.length > 0) await Promise.allSettled(cancels);
      }
    } catch {
      // State fetch failed — proceed with delete anyway
    }

    // 2. Cancel any runs still active on the parent thread itself.
    try {
      const runsRes = await proxyToAgent(`/threads/${slug}/runs`, {}, authHeaders);
      if (runsRes.ok) {
        const runs: Array<{ run_id: string; status: string }> =
          await runsRes.json();
        const cancels: Promise<unknown>[] = [];
        for (const run of runs) {
          if (run.status === "running" || run.status === "pending") {
            cancels.push(
              proxyToAgent(
                `/threads/${slug}/runs/${run.run_id}/cancel`,
                { method: "POST" },
                authHeaders
              ).catch(() => {})
            );
          }
        }
        if (cancels.length > 0) await Promise.allSettled(cancels);
      }
    } catch {
      // Runs fetch failed — proceed with delete anyway
    }

    // ── Delete from both our SQLite table and the platform ──────────────
    const [sqliteRes] = await Promise.allSettled([
      proxyToAgent(`/sessions/${slug}`, { method: "DELETE" }, authHeaders),
      proxyToAgent(`/threads/${slug}`, { method: "DELETE" }, authHeaders),
    ]);

    if (sqliteRes.status === "fulfilled" && sqliteRes.value.ok) {
      return NextResponse.json({ ok: true });
    }

    // Even if SQLite delete failed, the platform delete might have succeeded
    return NextResponse.json({ ok: true });
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}
