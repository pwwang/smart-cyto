import { NextRequest, NextResponse } from "next/server";

const AGENT_SERVER =
  process.env.AGENT_URL ||
  process.env.LANGGRAPH_DEPLOYMENT_URL ||
  "http://localhost:8123";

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
 * Proxy session (thread) CRUD to the LangGraph Platform API's /threads endpoints.
 *
 * Mapping:
 *   GET    /api/sessions                  -> POST /threads/search
 *   POST   /api/sessions                  -> POST /threads
 *   GET    /api/sessions/[id]             -> GET  /threads/[id]
 *   GET    /api/sessions/[id]/state       -> GET  /threads/[id]/state (messages in AG-UI format)
 *   PATCH  /api/sessions/[id]             -> PATCH /threads/[id]
 *   DELETE /api/sessions/[id]             -> DELETE /threads/[id]
 */

async function proxyToAgent(path: string, options: RequestInit = {}) {
  const url = `${AGENT_SERVER}${path}`;
  const res = await fetch(url, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...options.headers,
    },
  });
  return res;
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
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");
    const searchParams = req.nextUrl.searchParams;

    if (slug) {
      // GET /api/sessions/{id}/state -> GET /threads/{id}/state
      // Returns the full LangGraph thread state with messages in AG-UI format
      if (slug.endsWith("/state")) {
        const threadId = slug.replace("/state", "");
        const stateRes = await proxyToAgent(`/threads/${threadId}/state`);
        if (!stateRes.ok) {
          return NextResponse.json(
            { error: "Failed to fetch thread state" },
            { status: stateRes.status }
          );
        }
        const state = await stateRes.json();
        const rawMessages = state?.values?.messages ?? [];
        const asyncTasks = state?.values?.async_tasks ?? {};
        // Convert LangChain-format messages to AG-UI format
        const messages = rawMessages
          .filter((m: Record<string, unknown>) => m.type !== "system")
          .map(langChainToAGUIMessage);
        return NextResponse.json({ messages, async_tasks: asyncTasks });
      }

      // GET /api/sessions/{id} -> GET /threads/{id}
      const res = await proxyToAgent(`/threads/${slug}`);
      if (!res.ok) {
        return NextResponse.json(
          { error: "Session not found" },
          { status: res.status }
        );
      }
      const thread = await res.json();
      return NextResponse.json(threadToSession(thread));
    } else {
      // GET /api/sessions -> POST /threads/search
      const limit = parseInt(searchParams.get("limit") || "10");
      const offset = parseInt(searchParams.get("offset") || "0");
      const search = searchParams.get("search") || "";

      const body: Record<string, unknown> = {
        limit,
        offset,
        sort_by: "updated_at",
        sort_order: "desc",
      };

      // Filter by metadata.name if search provided
      if (search) {
        body.metadata = { name: search };
      }

      const res = await proxyToAgent("/threads/search", {
        method: "POST",
        body: JSON.stringify(body),
      });

      if (!res.ok) {
        return NextResponse.json(
          { error: "Failed to fetch sessions" },
          { status: res.status }
        );
      }

      const threads = await res.json();
      // Response is an array of threads.
      // Filter out subagent threads (graph_id != "sample_agent") but keep
      // threads without any graph_id (empty threads, pre-first-run).
      const rawThreads = (Array.isArray(threads) ? threads : []).filter(
        (t: Record<string, unknown>) => {
          const metadata = (t.metadata as Record<string, unknown>) || {};
          const graphId = metadata.graph_id;
          return !graphId || graphId === "sample_agent";
        }
      );

      // Filter out suggestion threads — CopilotKit's dynamic suggestion
      // engine clones the default agent, assigns a random threadId, and
      // runs the agent to generate suggestions. This creates phantom
      // threads on the LangGraph server with graph_id === "sample_agent".
      // Detect them by checking the first human message.
      const SUGGESTION_MARKER = "Suggest what the user could say next";
      const suggestionThreadIds = new Set<string>();

      for (const thread of rawThreads) {
        const metadata = (thread.metadata as Record<string, unknown>) || {};
        // Only check untitled threads — real sessions get auto-titled
        if (metadata.name) continue;

        try {
          const stateRes = await proxyToAgent(
            `/threads/${thread.thread_id}/state`
          );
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
              suggestionThreadIds.add(thread.thread_id as string);
            }
          }
        } catch {
          // Skip threads we can't check — don't hide them
        }
      }

      // Fire-and-forget cleanup of suggestion threads from the server
      for (const threadId of suggestionThreadIds) {
        proxyToAgent(`/threads/${threadId}`, { method: "DELETE" }).catch(
          () => {}
        );
      }

      const sessions = rawThreads
        .filter(
          (t: Record<string, unknown>) =>
            !suggestionThreadIds.has(t.thread_id as string)
        )
        .map(threadToSession);

      return NextResponse.json(sessions);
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
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");
    const body = await req.json().catch(() => ({}));

    if (slug) {
      // POST /api/sessions/{id}/auto-title or other actions
      // Not routed to agent — handled separately if needed
      return NextResponse.json({ error: "Not found" }, { status: 404 });
    } else {
      // POST /api/sessions -> POST /threads
      const res = await proxyToAgent("/threads", {
        method: "POST",
        body: JSON.stringify({
          metadata: body.metadata || {},
        }),
      });

      if (!res.ok) {
        return NextResponse.json(
          { error: "Failed to create session" },
          { status: res.status }
        );
      }

      const thread = await res.json();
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
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");

    if (!slug) {
      return NextResponse.json(
        { error: "Session ID required" },
        { status: 400 }
      );
    }

    const body = await req.json();
    // PATCH /api/sessions/{id} -> PATCH /threads/{id}
    const patchBody: Record<string, unknown> = {};

    // Support both { name } shorthand and { metadata: { name } } full form
    if (body.name !== undefined) {
      patchBody.metadata = { ...((body.metadata as Record<string, unknown>) || {}), name: body.name };
    } else if (body.metadata) {
      patchBody.metadata = body.metadata;
    }

    const res = await proxyToAgent(`/threads/${slug}`, {
      method: "PATCH",
      body: JSON.stringify(patchBody),
    });

    if (!res.ok) {
      return NextResponse.json(
        { error: "Failed to update session" },
        { status: res.status }
      );
    }

    const thread = await res.json();
    return NextResponse.json(threadToSession(thread));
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
    const slug = req.nextUrl.pathname.replace("/api/sessions", "").replace(/^\//, "");

    if (!slug) {
      return NextResponse.json(
        { error: "Session ID required" },
        { status: 400 }
      );
    }

    // DELETE /api/sessions/{id} -> DELETE /threads/{id}
    const res = await proxyToAgent(`/threads/${slug}`, {
      method: "DELETE",
    });

    if (!res.ok) {
      return NextResponse.json(
        { error: "Failed to delete session" },
        { status: res.status }
      );
    }

    return NextResponse.json({ ok: true });
  } catch (error) {
    console.error("Session API error:", error);
    return NextResponse.json(
      { error: "Session server unavailable" },
      { status: 502 }
    );
  }
}
